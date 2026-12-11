"""Forms for uploading a file and editing a contract's rules - Hriday Agarwal."""

from django import forms
from django.forms import BaseFormSet, formset_factory

from .models import Contract, Dataset, ValidationRule
from .validation import MAX_FILE_BYTES, TYPE_NAMES, check_pattern

MAX_RULES = 100
MAX_VALUES = 200

RuleType = ValidationRule.RuleType


class DatasetChoice(forms.ModelChoiceField):
    def label_from_instance(self, dataset):
        return f"{dataset.name} (owner: {dataset.owner.username})"


class UploadForm(forms.Form):
    dataset = DatasetChoice(
        queryset=Dataset.objects.none(),
        empty_label="Choose a dataset",
        help_text="Only datasets with a contract in force are listed.",
    )
    file = forms.FileField(
        label="CSV file",
        max_length=200,
        help_text=f"Up to {MAX_FILE_BYTES // (1024 * 1024)} MB, with column names in the first row.",
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["dataset"].queryset = (
            Dataset.objects.filter(contracts__status=Contract.Status.ACTIVE)
            .select_related("owner").distinct()
        )

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if not upload.name.lower().endswith(".csv"):
            raise forms.ValidationError("Choose a .csv file. A spreadsheet can be saved as CSV first.")
        if upload.size > MAX_FILE_BYTES:
            raise forms.ValidationError(f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
        return upload


def _number(value):
    """24.0 is stored as 24, so a rule reads the way it was typed."""
    return int(value) if value is not None and value.is_integer() else value


class RuleForm(forms.Form):
    """One rule. The parameters it needs depend on its type; clean() reads the
    ones that apply and ignores the rest."""

    DATA_TYPES = [("", "Choose a type"), ("integer", "Whole number"),
                  ("decimal", "Number"), ("date", "Date (YYYY-MM-DD)")]

    column_name = forms.CharField(label="Column", max_length=100)
    rule_type = forms.ChoiceField(label="Check", choices=[("", "Choose a check"), *RuleType.choices])
    data_type = forms.ChoiceField(label="Data type", choices=DATA_TYPES, required=False)
    minimum = forms.FloatField(label="Minimum", required=False)
    maximum = forms.FloatField(label="Maximum", required=False)
    values = forms.CharField(label="Allowed values, one per line", required=False, max_length=5000,
                             widget=forms.Textarea(attrs={"rows": 3}))
    pattern = forms.CharField(label="Pattern (regular expression)", required=False, max_length=200, strip=False)

    def clean(self):
        data = super().clean()
        kind = data.get("rule_type")
        params = {}
        if kind == RuleType.TYPE_MATCH:
            if not data.get("data_type"):
                self.add_error("data_type", "Choose a data type.")
            params = {"type": data.get("data_type")}
        elif kind == RuleType.RANGE:
            low, high = data.get("minimum"), data.get("maximum")
            if not self.errors.get("minimum") and not self.errors.get("maximum"):
                if low is None and high is None:
                    self.add_error("minimum", "Enter a minimum, a maximum, or both.")
                elif low is not None and high is not None and low > high:
                    self.add_error("maximum", "The maximum is below the minimum.")
            params = {key: _number(value) for key, value in (("min", low), ("max", high)) if value is not None}
        elif kind == RuleType.ALLOWED_VALUES:
            lines = (line.strip() for line in data.get("values", "").splitlines())
            values = list(dict.fromkeys(line for line in lines if line))
            if not self.errors.get("values"):
                if not values:
                    self.add_error("values", "List at least one value.")
                elif len(values) > MAX_VALUES:
                    self.add_error("values", f"List at most {MAX_VALUES} values.")
            params = {"values": values}
        elif kind == RuleType.REGEX and not self.errors.get("pattern"):
            try:
                check_pattern(data.get("pattern", ""))
            except ValueError as error:
                self.add_error("pattern", str(error))
            params = {"pattern": data.get("pattern", "")}
        data["parameters"] = params
        return data


class BaseRuleFormSet(BaseFormSet):
    def add_fields(self, form, index):
        super().add_fields(form, index)
        form.fields["DELETE"].label = "Remove this rule"

    def kept(self):
        return [form.cleaned_data for form in self.forms
                if form.cleaned_data.get("rule_type") and not form.cleaned_data.get("DELETE")]

    def clean(self):
        # Errors in a rule being removed do not count; Django ignores them too.
        if any(form.errors for form in self.forms if not self._should_delete_form(form)):
            return
        rules = self.kept()
        if not rules:
            raise forms.ValidationError("A contract needs at least one rule.")
        seen = set()
        for rule in rules:
            key = (rule["column_name"], rule["rule_type"])
            if key in seen:
                label = RuleType(rule["rule_type"]).label
                raise forms.ValidationError(f"The column {key[0]} has two {label} rules. Keep one.")
            seen.add(key)


RuleFormSet = formset_factory(
    RuleForm, formset=BaseRuleFormSet, extra=1, can_delete=True,
    max_num=MAX_RULES, absolute_max=MAX_RULES, validate_max=True,
)


class ChangeNoteForm(forms.Form):
    change_note = forms.CharField(label="What changed, and why", max_length=255)


def rule_initial(rule):
    """The form values that show a stored rule."""
    params = rule.parameters if isinstance(rule.parameters, dict) else {}
    values = params.get("values")
    return {
        "column_name": rule.column_name,
        "rule_type": rule.rule_type,
        "data_type": TYPE_NAMES.get(str(params.get("type", "")).lower(), ""),
        "minimum": params.get("min"),
        "maximum": params.get("max"),
        "values": "\n".join(map(str, values)) if isinstance(values, list) else "",
        "pattern": params.get("pattern", ""),
    }
