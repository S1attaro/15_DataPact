"""
Upload a file, and edit a contract's rules - Hriday Agarwal.

Both write to the shared workspace, so both are staff-only, like registering a
dataset. can_upload() and can_edit_rules() are the one place each decision is
made on the request itself; the pages also hide what an account cannot do.
"""

import hashlib
import json
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import Contract, Dataset, ValidationRule, ValidationRun, Violation
from .rule_text import FIELDS, MAX_TEXT, apply_text
from .upload_forms import MAX_RULES, ChangeNoteForm, RuleFormSet, UploadForm, rule_initial
from .validation import check_file

Status = Contract.Status


def can_upload(user):
    return user.is_active and user.is_staff


def can_edit_rules(user):
    return user.is_active and user.is_staff


def active_contract(dataset):
    """The version in force: the highest-numbered Active one."""
    return dataset.contracts.filter(status=Status.ACTIVE).order_by("-version_number").first()


# --- Upload -----------------------------------------------------------------

def safe_file_name(name):
    """The name to record. It is shown on pages and written to the CSV export,
    where a leading = + - or @ would be run as a formula by a spreadsheet."""
    name = re.sub(r"[^\w .()-]", "_", name).lstrip(" .-_")
    return name[:200] or "upload.csv"


@login_required
@require_http_methods(["GET", "POST"])
def upload(request):
    """Check one CSV file against a dataset's contract in force, and record the
    run. The file is read in memory and never stored."""
    allowed = can_upload(request.user)
    if request.method == "POST":
        if not allowed:
            raise PermissionDenied("Only staff can upload files.")
        form = UploadForm(request.POST, request.FILES)
        if form.is_valid():
            return _check_upload(request, form.cleaned_data["dataset"], form.cleaned_data["file"])
        chosen = None
    else:
        pk = request.GET.get("dataset", "")
        chosen = Dataset.objects.filter(pk=pk).first() if re.fullmatch(r"[0-9]{1,9}", pk) else None
        form = UploadForm(initial={"dataset": chosen.pk if chosen else None})

    contract = active_contract(chosen) if chosen else None
    return render(request, "data_quality/upload.html", {
        "form": form,
        "can_upload": allowed,
        "chosen": chosen,
        "contract": contract,
        "columns": sorted(set(contract.rules.values_list("column_name", flat=True))) if contract else [],
    })


def _check_upload(request, dataset, file):
    contract = active_contract(dataset)
    if contract is None:
        messages.error(request, "This dataset has no contract in force, so the file was not checked.")
        return redirect(dataset.get_absolute_url())

    started = timezone.now()
    outcome = check_file(list(contract.rules.all()), file.read())
    name = safe_file_name(file.name)
    with transaction.atomic():
        run = ValidationRun.objects.create(
            contract=contract, submitted_by=request.user, file_name=name, row_count=outcome.row_count,
            status=outcome.status, started_at=started, finished_at=timezone.now(),
        )
        Violation.objects.bulk_create(
            Violation(run=run, rule=breach.rule, failed_row_count=breach.count,
                      sample_values=breach.samples, message=breach.message)
            for breach in outcome.breaches
        )

    checked = f"{name} was checked against contract v{contract.version_number}"
    if outcome.status == ValidationRun.Status.PASSED:
        rows = outcome.row_count
        messages.success(request, f"{checked} and passed: {rows:,} row{'' if rows == 1 else 's'}, every rule met.")
    elif outcome.status == ValidationRun.Status.FAILED:
        broken = len(outcome.breaches)
        messages.warning(request, f"{checked} and failed: {broken} rule{'' if broken == 1 else 's'} broken. "
                                  "See Violations below.")
    else:
        messages.error(request, f"{name} could not be checked. {outcome.problem}")
    return redirect(dataset.get_absolute_url())


# --- Edit rules -------------------------------------------------------------

def editing_source(dataset):
    """
    (contract, is_draft): the version the editor starts from.

    An unused draft newer than the version in force is edited in place.
    Anything else is only a starting point, because a version that has been in
    force is never edited: saving makes a new version.
    """
    newest = dataset.contracts.order_by("-version_number").first()
    if newest and newest.status == Status.DRAFT and not newest.runs.exists():
        return newest, True
    return active_contract(dataset) or newest, False


def fingerprint(dataset, source):
    """Changes whenever the rules being edited, or the versions, change, so a
    stale page cannot overwrite somebody else's save."""
    versions = list(dataset.contracts.order_by("pk").values_list("pk", "status"))
    rules = list(source.rules.order_by("pk").values_list("pk", "column_name", "rule_type", "parameters")) if source else []
    return hashlib.sha256(json.dumps([versions, rules], default=str).encode()).hexdigest()


def form_rows(formset):
    """The rules as they stand in a submitted form, saved or not, valid or not."""
    rows = []
    for form in formset.forms:
        row = {name: form[name].value() or "" for name in FIELDS}
        if (row["column_name"] or row["rule_type"]) and not form["DELETE"].value():
            rows.append(row)
    return rows


@login_required
@require_http_methods(["GET", "POST"])
def rules_edit(request, pk):
    dataset = get_object_or_404(Dataset, pk=pk)
    if not can_edit_rules(request.user):
        raise PermissionDenied("Only staff can edit contract rules.")
    source, is_draft = editing_source(dataset)
    initial = [rule_initial(rule) for rule in source.rules.all()] if source else []
    token = fingerprint(dataset, source)
    typed = None  # what came of "Type your changes": text, done, missed

    if request.method == "POST":
        if request.POST.get("token") != token:
            messages.error(request, "The rules changed after you opened this page, so your edits were not saved. "
                                    "Here is the current version.")
            return redirect("data_quality:rules-edit", pk=dataset.pk)
        # No initial here: the submitted rows may no longer line up with the
        # saved ones (a typed change can remove a row), and Django would read
        # a row that equals the saved rule at its position as left blank.
        formset = RuleFormSet(request.POST, prefix="rules")
        note = ChangeNoteForm(request.POST)
        if request.POST.get("action") == "type":
            text = request.POST.get("typed", "")[:MAX_TEXT]
            rows, done, missed = apply_text(text, form_rows(formset))
            typed = {"done": done, "missed": missed, "text": "\n".join(sentence for sentence, _ in missed)}
            formset = RuleFormSet(initial=rows, prefix="rules")
            reason = request.POST.get("change_note", "").strip() or "; ".join(done)
            note = ChangeNoteForm(initial={"change_note": reason[:255]})
        # Both are checked, so every problem is shown at once.
        elif all([formset.is_valid(), note.is_valid()]):
            activate = request.POST.get("action") == "activate"
            try:
                contract = save_rules(dataset, source if is_draft else None, formset.kept(),
                                      note.cleaned_data["change_note"], activate)
            except IntegrityError:
                messages.error(request, "Somebody else saved a version at the same moment. Please try again.")
                return redirect("data_quality:rules-edit", pk=dataset.pk)
            if activate:
                messages.success(request, f"Contract v{contract.version_number} is now in force. "
                                          "The next upload is checked against it.")
            else:
                messages.success(request, f"Contract v{contract.version_number} saved as a draft. "
                                          "It checks nothing until you put it in force.")
            return redirect(f"{reverse('data_quality:dataset-detail', args=[dataset.pk])}")
    else:
        formset = RuleFormSet(initial=initial, prefix="rules")
        note = ChangeNoteForm(initial={"change_note": source.change_note if is_draft else ""})

    if is_draft:
        number = source.version_number
    else:
        newest = dataset.contracts.order_by("-version_number").first()
        number = newest.version_number + 1 if newest else 1
    return render(request, "data_quality/rules_edit.html", {
        "dataset": dataset, "source": source, "is_draft": is_draft, "active": active_contract(dataset),
        "number": number, "formset": formset, "note": note, "token": token, "max_rules": MAX_RULES,
        "has_errors": request.method == "POST" and typed is None, "typed": typed, "max_text": MAX_TEXT,
    })


@transaction.atomic
def save_rules(dataset, draft, rules, change_note, activate):
    """Save rules into the draft, or into a new version when draft is None."""
    if draft is None:
        newest = dataset.contracts.order_by("-version_number").first()
        contract = Contract(dataset=dataset, version_number=newest.version_number + 1 if newest else 1)
    else:
        contract = draft
        contract.rules.all().delete()
    contract.change_note = change_note
    if activate:
        dataset.contracts.filter(status=Status.ACTIVE).update(status=Status.RETIRED)
        contract.status = Status.ACTIVE
    contract.save()
    ValidationRule.objects.bulk_create(
        ValidationRule(contract=contract, column_name=rule["column_name"],
                       rule_type=rule["rule_type"], parameters=rule["parameters"])
        for rule in rules
    )
    return contract
