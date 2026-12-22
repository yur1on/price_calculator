from datetime import time, timedelta
from unittest.mock import patch
from django.test import TestCase, Client
from django.utils import timezone
from django.urls import reverse
from crm.models import CRMOrder
from repairs.models import Appointment, PhoneBrand, PhoneModel, RepairType, WorkingHour, WorkshopDayCapacity
from tenancy.test_react_orders import ReactRepairOrderTests


class PlanningTests(TestCase):
    setUpTestData=classmethod(ReactRepairOrderTests.setUpTestData.__func__)
    account=staticmethod(ReactRepairOrderTests.account)
    route=ReactRepairOrderTests.route
    intake_payload=ReactRepairOrderTests.intake_payload
    create_order=ReactRepairOrderTests.create_order

    def setUp(self):
        from tenancy.models import Organization
        Organization.objects.filter(slug='tehsfera').exclude(pk=self.organization.pk).update(slug='planning-baseline')
        self.organization.slug='tehsfera';self.organization.save()
        self.owner.is_superuser=True;self.owner.save()
        self.client.force_login(self.owner)
        brand=PhoneBrand.objects.create(organization=self.organization,name='Planning',slug='planning')
        phone=PhoneModel.objects.create(brand=brand,name='Phone',slug='planning-phone')
        service=RepairType.objects.create(organization=self.organization,name='Display',slug='planning-display')
        start=timezone.now()-timedelta(days=1)
        self.booking=Appointment.objects.create(organization=self.organization,phone_model=phone,repair_type=service,
            start=start,end=start+timedelta(minutes=120),customer_name='Planning Client',customer_phone='+375290001122',price_original=200,price_final=200)
        WorkingHour.objects.create(organization=self.organization,weekday=timezone.localdate().weekday(),start=time(9),end=time(18))

    def url(self,name,**kwargs): return self.route('repair_react_'+name,**kwargs)

    def test_scoped_list_filters_and_shells_preserve_bookings(self):
        foreign=Appointment.objects.get(pk=self.booking.pk);foreign.pk=None;foreign.organization=self.other;foreign.save()
        before=Appointment.objects.count()
        response=self.client.get(self.url('appointments_api'))
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual([row['id'] for row in response.json()['items']],[self.booking.pk])
        self.assertEqual(self.client.get(self.url('appointments_api'),{'period':'today'}).json()['total'],0)
        self.assertEqual(self.client.get(self.url('appointments_api'),{'page':'garbage'}).status_code,404)
        for name in ('appointments','capacity'):
            self.assertEqual(self.client.get(self.url(name)).status_code,200)
        self.assertEqual(Appointment.objects.count(),before)
        self.assertEqual(CRMOrder.objects.count(),0)

    def test_capacity_reuses_forecast_and_rejects_stale_or_invalid_writes(self):
        data=self.client.get(self.url('capacity_api')).json()
        self.assertEqual(len(data['days']),7)
        self.assertTrue(data['can_edit'])
        payload={**data['form'],'capacity_minutes':600,'reserve_minutes':100,'manual_adjustment_minutes':0}
        payload.pop('is_closed')
        response=self.client.post(self.url('capacity_api'),payload)
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(WorkshopDayCapacity.objects.get(date=timezone.localdate()).effective_capacity,500)
        self.assertEqual(self.client.post(self.url('capacity_api'),payload).status_code,409)
        self.assertEqual(self.client.get(self.url('capacity_api'),{'date':'0000-01-01'}).status_code,400)
        self.assertEqual(self.client.get(self.url('capacity_api'),{'date':'9999-12-31'}).status_code,400)
        self.assertEqual(self.client.get(self.url('capacity_api')).json()['days'][0]['effective'],500)

    def test_no_show_csrf_rights_and_foreign_record(self):
        browser=Client(enforce_csrf_checks=True);browser.force_login(self.owner)
        self.assertEqual(browser.post(self.url('appointment_no_show',pk=self.booking.pk)).status_code,403)
        self.assertEqual(self.client.post(self.url('appointment_no_show',pk=self.booking.pk)).status_code,200)
        self.assertEqual(self.client.post(self.url('appointment_no_show',pk=self.booking.pk)).status_code,200)
        self.booking.refresh_from_db();self.assertEqual(self.booking.status,'no_show')
        self.client.force_login(self.master)
        self.assertEqual(self.client.get(self.url('appointments_api')).status_code,403)
        self.assertEqual(self.client.post(self.url('capacity_api'),{'date':str(timezone.localdate())}).status_code,403)

    def test_intake_prefill_link_and_replay_use_existing_intake(self):
        url=self.url('appointment_intake',pk=self.booking.pk)
        response=self.client.get(url)
        self.assertEqual(response.status_code,200,response.content)
        data=response.json()
        self.assertEqual(data['prefill']['estimated_work_minutes_snapshot'],'120')
        fields={**data['prefill'],'token':data['token']}
        response=self.client.post(url,fields)
        self.assertEqual(response.status_code,201,response.content)
        order=CRMOrder.objects.get(pk=response.json()['id'])
        self.assertEqual(order.source_appointment,self.booking)
        self.booking.refresh_from_db();self.assertEqual(self.booking.status,'done')
        replay=self.client.post(url,fields)
        self.assertEqual(replay.status_code,200,replay.content)
        self.assertEqual(replay.json()['id'],order.pk)
        self.assertEqual(CRMOrder.objects.count(),1)

    def test_intake_rollback_and_canceled_booking(self):
        url=self.url('appointment_intake',pk=self.booking.pk)
        data=self.client.get(url).json();fields={**data['prefill'],'token':data['token']}
        with patch.object(CRMOrder,'save',side_effect=RuntimeError('test rollback')):
            with self.assertRaises(RuntimeError): self.client.post(url,fields)
        self.assertEqual(CRMOrder.objects.count(),0)
        self.booking.refresh_from_db();self.assertEqual(self.booking.status,'new')
        self.booking.status='cancelled';self.booking.save()
        self.assertEqual(self.client.post(url,fields).status_code,409)

    def test_other_organization_has_no_legacy_planning_access(self):
        self.assertEqual(self.client.get(self.url('appointments_api',organization=self.other)).status_code,404)
        foreign=Appointment.objects.get(pk=self.booking.pk);foreign.pk=None;foreign.organization=self.other;foreign.save()
        self.assertEqual(self.client.post(self.url('appointment_no_show',pk=foreign.pk)).status_code,404)

    def test_online_policy_settings_are_owner_only_and_validate_limit(self):
        url=self.route('repair_react_booking_settings')
        response=self.client.get(url)
        self.assertEqual(response.status_code,200,response.content)
        self.assertFalse(response.json()['include_internal'])
        self.assertEqual(self.client.post(url,{'repairs_max_parallel_appointments':'0'}).status_code,400)
        response=self.client.post(url,{'repairs_max_parallel_appointments':'3','include_internal':'on'})
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(response.json(),{'repairs_max_parallel_appointments':3,'include_internal':True})
        self.client.force_login(self.master)
        self.assertEqual(self.client.get(url).status_code,403)
        self.assertEqual(self.client.post(url,{'repairs_max_parallel_appointments':'9'}).status_code,403)

    def test_sidebar_badges_match_forecast_and_only_count_pending_current_bookings(self):
        start=timezone.now()+timedelta(days=1)
        row=Appointment.objects.get(pk=self.booking.pk);row.pk=None;row.start=start;row.end=start+timedelta(hours=2);row.save()
        pending=row.pk
        row.pk=None;row.organization=self.other;row.save()
        row.pk=None;row.organization=self.organization;row.status='done';row.save()
        response=self.client.get(self.url('planning_badges'))
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(response.json()['appointments'],1)
        self.assertEqual(response.json()['capacity_percent'],self.client.get(self.url('capacity_api')).json()['days'][0]['percent'])
        Appointment.objects.filter(pk=pending).update(status='cancelled')
        self.assertEqual(self.client.get(self.url('planning_badges')).json()['appointments'],0)
        self.client.force_login(self.master)
        self.assertEqual(self.client.get(self.url('planning_badges')).status_code,403)
