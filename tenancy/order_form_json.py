from django.http import JsonResponse


def wants_json(request):
    return "application/json" in request.headers.get("Accept", "")


def form_json(form, *, number, status, has_parts=False):
    return JsonResponse({"number": number, "status": status, "has_parts": has_parts,
        "fields": [{"name": field.name, "label": field.label, "value": field.value(),
            "hidden": field.is_hidden, "required": field.field.required,
            "kind": "checkbox" if getattr(field.field.widget, "input_type", "") == "checkbox" else "select"
                if hasattr(field.field, "choices") else "textarea" if field.field.widget.__class__.__name__ == "Textarea" else "text",
            "choices": list(field.field.choices) if hasattr(field.field, "choices") else []}
            for field in form], "errors": form.errors.get_json_data()}, status=422 if form.errors else 200)
