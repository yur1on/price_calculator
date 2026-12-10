"""Route existing staff bookmarks to the internal React CRM."""
from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.deprecation import MiddlewareMixin

class LegacyCRMNavigationMiddleware(MiddlewareMixin):
    def process_view(self,request,view_func,view_args,view_kwargs):
        if not getattr(settings,"CRM_REACT_ENABLED",True) or request.method not in {"GET","HEAD"}:
            return None
        match=request.resolver_match
        if not match:
            return None
        if match.namespace=="crm":
            screens={
                "dashboard":"orders","order_list":"orders","work_queue":"orders",
                "order_create":"orders/new","order_detail":f"orders/{view_kwargs.get('pk')}",
                "client_list":"clients","client_create":"clients","client_detail":f"clients/{view_kwargs.get('pk')}",
                "settings":"settings","analytics":"analytics",
            }
            if match.url_name in screens:
                return redirect("/crm/workspace/tehsfera/repair/react/"+screens[match.url_name]+"/")
        if match.namespace in {"finance","master"}:
            name=match.url_name or ""
            screen="finance"
            if match.namespace=="master":
                screen="my-salary"
            elif any(key in name for key in ["payroll","salary","master","distributed"]):
                screen="payroll"
            elif any(key in name for key in ["part","stock","receipt","warehouse"]):
                screen="stock"
            elif "supplier" in name:
                screen="suppliers"
            return redirect("/crm/workspace/tehsfera/repair/react/"+screen+"/")
        return None
