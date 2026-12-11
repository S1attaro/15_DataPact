// The rule editor (rules_edit.html) - Hriday Agarwal.
// Shows only the parameters a check uses, and adds blank rules.
(function () {
    var form = document.querySelector("[data-rules-editor]");
    if (!form) return;
    var list = form.querySelector("[data-rules]");
    var blank = form.querySelector("[data-blank-rule]");
    var add = form.querySelector("[data-add-rule]");
    var total = form.querySelector('[name="rules-TOTAL_FORMS"]');

    function refresh(row) {
        var kind = row.querySelector('select[name$="-rule_type"]').value;
        row.querySelectorAll("[data-for]").forEach(function (part) {
            part.hidden = part.getAttribute("data-for") !== kind;
        });
    }

    list.querySelectorAll("[data-rule]").forEach(refresh);
    list.addEventListener("change", function (event) {
        if (/-rule_type$/.test(event.target.name)) refresh(event.target.closest("[data-rule]"));
    });

    add.hidden = false;
    add.addEventListener("click", function () {
        var count = Number(total.value);
        if (count >= Number(form.getAttribute("data-max"))) return;
        var holder = document.createElement("div");
        holder.innerHTML = blank.innerHTML.replace(/__prefix__/g, count);
        var row = holder.querySelector("[data-rule]");
        list.appendChild(row);
        total.value = count + 1;
        refresh(row);
        row.querySelector("input").focus();
    });
})();
