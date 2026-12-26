from decimal import Decimal
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from accounts.models import AccountProfile
from accounts.services import approve_master
from crm.models import CRMOrder, CRMEvent
from crm.tests.test_crm import CRMBase
from crm.tests import test_issue_flow as issue_tests
from finance.models import RepairFinance, RepairPart

class WarrantyAutoPrintTests(CRMBase):
    ready_order = issue_tests.OrderIssueTests.ready_order
    issue = issue_tests.OrderIssueTests.issue

    def test_print_flag_is_only_after_success_and_consumed_on_card(self):
        order=self.ready_order()
        self.assertNotIn(str(order.pk),self.client.session.get('crm_warranty_auto_print',[]))
        response=self.issue(order)
        self.assertEqual(response.status_code,302)
        self.assertIn(str(order.pk),self.client.session['crm_warranty_auto_print'])
        card=self.client.get(reverse('crm:order_detail',args=[order.pk]))
        self.assertContains(card,'data-issued-warranty')
        self.assertContains(card,reverse('crm:warranty',args=[order.pk])+'?print=1')
        self.assertContains(card,'Распечатать гарантийный талон')
        self.assertNotContains(self.client.get(reverse('crm:order_detail',args=[order.pk])),'data-issued-warranty')

    def test_failed_issue_has_no_automatic_print(self):
        order=self.ready_order()
        response=self.issue(order,paid_amount='1.00')
        self.assertEqual(response.status_code,200)
        self.assertNotIn(str(order.pk),self.client.session.get('crm_warranty_auto_print',[]))
        order.refresh_from_db();self.assertEqual(order.status,'ready');self.assertIsNone(order.finance_repair_id)
        self.assertNotContains(self.client.get(reverse('crm:order_detail',args=[order.pk])),'data-issued-warranty')

    def test_existing_ticket_print_only_when_issued_and_requested(self):
        order=self.ready_order();url=reverse('crm:warranty',args=[order.pk])
        self.assertNotContains(self.client.get(url+'?print=1'),'data-auto-print')
        self.issue(order);order.refresh_from_db()
        self.assertNotContains(self.client.get(url),'data-auto-print')
        response=self.client.get(url+'?print=1')
        self.assertTemplateUsed(response,'crm/documents/warranty.html')
        self.assertContains(response,'data-auto-print');self.assertContains(response,'window.print()');self.assertContains(response,'afterprint')
        self.assertContains(response,'Замена дисплея');self.assertContains(response,'90 дней')

    def test_repeated_documents_do_not_repeat_issue_or_finance(self):
        order=self.ready_order();self.issue(order);order.refresh_from_db()
        before=(order.issued_at,order.paid_amount,order.finance_repair_id,order.finance_repair.master_salary,RepairFinance.objects.count(),RepairPart.objects.count())
        for i in range(3):self.assertEqual(self.client.get(reverse('crm:warranty',args=[order.pk])+'?print=1').status_code,200)
        order.refresh_from_db()
        self.assertEqual(before,(order.issued_at,order.paid_amount,order.finance_repair_id,order.finance_repair.master_salary,RepairFinance.objects.count(),RepairPart.objects.count()))
        self.assertEqual(order.events.filter(event_type=CRMEvent.Type.STATUS,new_value='Выдано').count(),1)

    def test_approved_master_can_issue_and_print(self):
        user=get_user_model().objects.create_user('print-master',password='test')
        profile=AccountProfile.objects.create(user=user,role=AccountProfile.Role.MASTER,approval_status=AccountProfile.Approval.PENDING)
        employee=approve_master(profile);self.client.force_login(user)
        order=self.ready_order(employee=employee)
        self.assertEqual(self.issue(order).status_code,302)
        self.assertContains(self.client.get(reverse('crm:order_detail',args=[order.pk])),'data-issued-warranty')
        self.assertContains(self.client.get(reverse('crm:warranty',args=[order.pk])+'?print=1'),'data-auto-print')

    def test_document_permission_is_not_bypassed(self):
        self.user.user_permissions.remove(Permission.objects.get(content_type__app_label='crm',codename='manage_documents'))
        order=self.ready_order();self.assertEqual(self.issue(order).status_code,302)
        self.assertNotContains(self.client.get(reverse('crm:order_detail',args=[order.pk])),'data-issued-warranty')
        self.assertEqual(self.client.get(reverse('crm:warranty',args=[order.pk])+'?print=1').status_code,403)
