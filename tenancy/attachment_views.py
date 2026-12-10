from pathlib import Path
from django.db import transaction
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_GET
from crm.forms import AttachmentForm
from crm.models import CRMAttachment, CRMEvent, CRMOrder
from .order_services import order_visible_to_member, order_writable_by_member

@require_http_methods(["GET","POST"])
def attachments(request,slug,pk):
    order_visible_to_member(request.organization,request.user,request.tenant.member,pk)
    order=get_object_or_404(CRMOrder,pk=pk,organization=request.organization)
    if request.method=="GET":
        return JsonResponse({"items":[
            {"id":item.pk,"name":item.original_name,"description":item.description,
             "url":reverse("tenant_crm:attachment_download",kwargs={"slug":slug,"pk":pk,"attachment_pk":item.pk})}
            for item in order.attachments.order_by("pk")
        ]})
    order_writable_by_member(request.organization,request.user,request.tenant.member,pk)
    form=AttachmentForm(request.POST,request.FILES)
    if not form.is_valid():
        return JsonResponse({"error":"Проверьте выбранный файл.","errors":form.errors},status=400)
    if form.cleaned_data["file"].size>20*1024*1024:
        return JsonResponse({"error":"Максимальный размер файла — 20 МБ."},status=400)
    item=form.save(commit=False)
    item.order=order
    item.uploaded_by=request.user
    item.original_name=Path(item.file.name).name
    try:
        with transaction.atomic():
            item.save()
            CRMEvent.objects.create(order=order,author=request.user,event_type=CRMEvent.Type.ATTACHMENT,
                                    description=f"Добавлен файл «{item.original_name}».")
    except Exception:
        if item.file and item.file._committed:
            item.file.storage.delete(item.file.name)
        raise
    return JsonResponse({"id":item.pk},status=201)

@require_GET
def download(request,slug,pk,attachment_pk):
    order_visible_to_member(request.organization,request.user,request.tenant.member,pk)
    order=get_object_or_404(CRMOrder,pk=pk,organization=request.organization)
    item=get_object_or_404(CRMAttachment,order=order,pk=attachment_pk)
    response=FileResponse(item.file.open("rb"),as_attachment=True,filename=item.original_name)
    response["X-Content-Type-Options"]="nosniff"
    response["Cache-Control"]="private, no-store"
    return response
