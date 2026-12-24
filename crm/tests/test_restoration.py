from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from crm.models import CRMOrder
from finance.models import Employee

class DjangoRestorationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('restore-admin', 'restore@example.invalid', 'test-only-password')
        self.client.force_login(self.user)

    def test_quick_record_is_readable_and_cannot_be_changed(self):
        order = CRMOrder.objects.create(employee=Employee.objects.create(name='QA', default_percent=0), is_quick=True, quick_service_name='Сохранённая запись')
        url = reverse('crm:order_detail', args=[order.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'crm/preserved_order.html')
        self.assertContains(response, 'Сохранённая запись')
        self.assertEqual(self.client.post(url, {'status': 'issued'}).status_code, 403)
        order.refresh_from_db()
        self.assertEqual(order.status, 'accepted')

    def test_original_django_list_is_active(self):
        response = self.client.get(reverse('crm:order_list'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'crm/base.html')
        self.assertNotContains(response, '/static/repair/react/app.js')

    def test_annulled_record_and_history_are_preserved(self):
        from uuid import uuid4
        from finance.models import OrderAnnulment
        from crm.models import CRMEvent
        order = CRMOrder.objects.create(employee=Employee.objects.create(name='QA owner', default_percent=0, is_owner=True), is_quick=True)
        annulment = OrderAnnulment.objects.create(order=order, actor=self.user, operation_key=uuid4(), reason='Историческое аннулирование', return_parts=False, original_price=100)
        CRMEvent.objects.create(order=order, author=self.user, event_type='comment', description='Сохранённая история')
        response = self.client.get(reverse('crm:order_detail', args=[order.pk]))
        self.assertContains(response, 'Сохранённая история')
        self.assertEqual(self.client.post(reverse('crm:order_detail', args=[order.pk])).status_code, 403)
        self.assertTrue(OrderAnnulment.objects.filter(pk=annulment.pk, original_price=100).exists())
