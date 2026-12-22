from datetime import datetime,time,timedelta
from django.test import TestCase,override_settings
from django.utils import timezone
from repairs.models import Appointment,PhoneBrand,PhoneModel,RepairType,WorkingHour,BookingBlock,OnlineBookingSettings
from repairs.booking_capacity import CapacitySnapshot
from crm.models import CRMOrder,CRMClient,CRMDevice

@override_settings(REPAIRS_MAX_PARALLEL_APPOINTMENTS=2)
class OnlineChannelsTests(TestCase):
 def setUp(self):
  self.day=timezone.localdate()+timedelta(days=1)
  WorkingHour.objects.create(weekday=self.day.weekday(),start=time(9),end=time(18))
  brand=PhoneBrand.objects.create(name='Channels',slug='channels')
  self.phone=PhoneModel.objects.create(brand=brand,name='Phone',slug='channels-phone')
  self.service=RepairType.objects.create(name='Service',slug='channels-service')
 def dt(self,h,m=0):return timezone.make_aware(datetime.combine(self.day,time(h,m)))
 def book(self,start=12,end=18,source='ONLINE'):
  return Appointment.objects.create(phone_model=self.phone,repair_type=self.service,start=self.dt(start),end=self.dt(end),customer_name='Client',customer_phone='123',price_original=100,price_final=100,source=source)
 def available(self,h=12,m=0,minutes=120):return CapacitySnapshot(self.day,self.day).slot_is_available(self.dt(h,m),minutes,service_duration_minutes=minutes)
 def test_long_booking_keeps_second_channel_and_cancel_frees_it(self):
  self.assertTrue(self.available());self.book();self.assertTrue(self.available());second=self.book();self.assertFalse(self.available(12,30));second.status='cancelled';second.save();self.assertTrue(self.available(12,30))
 def test_manual_default_and_opt_in(self):
  first=self.book(source='MANUAL');self.book(source='MANUAL');self.assertTrue(self.available())
  OnlineBookingSettings.objects.create(include_internal=True)
  self.assertFalse(self.available())
 def test_sequential_bookings_do_not_count_as_simultaneous(self):
  self.book(12,13);self.book(13,14);self.assertTrue(self.available())
 def test_hours_blocks_and_days_off(self):
  self.assertFalse(self.available(17,30,120));self.assertTrue(self.available(17,30,30))
  BookingBlock.objects.create(date=self.day,start_time=time(12),end_time=time(13))
  self.assertFalse(self.available())
  WorkingHour.objects.all().delete();self.assertFalse(self.available(14))
 def test_conversion_and_backlog_do_not_double_count(self):
  first=self.book();client=CRMClient.objects.create(name='Client',phone='123');device=CRMDevice.objects.create(client=client,device_type='Phone')
  order=CRMOrder.objects.create(client=client,device=device,source_appointment=first,estimated_work_minutes_snapshot=9999)
  first.status='done';first.save();self.assertTrue(self.available())
  self.book();self.assertFalse(self.available())
  self.book(source='MANUAL');self.assertFalse(self.available())
 def test_daily_minutes_do_not_limit_channels(self):
  client=CRMClient.objects.create(name='Client',phone='123');device=CRMDevice.objects.create(client=client,device_type='Phone')
  CRMOrder.objects.create(client=client,device=device,estimated_work_minutes_snapshot=99999)
  self.assertTrue(self.available())
 def test_limit_override(self):
  OnlineBookingSettings.objects.create(repairs_max_parallel_appointments=1)
  self.book();self.assertFalse(self.available())


from django.test import TransactionTestCase
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

class BookingSourceMigrationTests(TransactionTestCase):
 def test_existing_rows_become_online_and_new_rows_default_manual(self):
  executor=MigrationExecutor(connection)
  leaves=executor.loader.graph.leaf_nodes()
  try:
   executor.migrate([('repairs','0014_appointment_organization_bookingblock_organization_and_more')])
   apps=executor.loader.project_state([('repairs','0014_appointment_organization_bookingblock_organization_and_more')]).apps
   brand=apps.get_model('repairs','PhoneBrand').objects.create(name='Migration',slug='migration')
   phone=apps.get_model('repairs','PhoneModel').objects.create(brand=brand,name='Phone',slug='migration-phone')
   service=apps.get_model('repairs','RepairType').objects.create(name='Service',slug='migration-service')
   model=apps.get_model('repairs','Appointment')
   stamp=timezone.now()
   data=dict(phone_model_id=phone.pk,repair_type_id=service.pk,start=stamp,end=stamp+timedelta(hours=1),customer_name='Preserved',customer_phone='123',price_original=100,price_final=100)
   row=model.objects.create(**data)
   MigrationExecutor(connection).migrate(leaves)
   current=Appointment.objects.get(pk=row.pk)
   self.assertEqual(current.source,'ONLINE')
   self.assertEqual((current.customer_name,current.start,current.end),('Preserved',stamp,stamp+timedelta(hours=1)))
   self.assertEqual(Appointment.objects.create(**data).source,'MANUAL')
  finally:
   MigrationExecutor(connection).migrate(leaves)
