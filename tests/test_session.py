"""Connection lifecycle uses synthetic messages only; no school or real browser."""
import copy
import unittest
from sjtu_course_watch.product import ProductController
from sjtu_course_watch.server import BRIDGE_PROTOCOL,VERSION
from test_product import directory,CONTEXT,row
from test_server import Clock,Peer,SilentNotifier

class SessionTests(unittest.TestCase):
 def setUp(self):
  self.clock=Clock();self.c=ProductController(notifier=SilentNotifier(),clock=self.clock,monotonic=self.clock)
  self.p=Peer();self.c.connect(self.p,'a'*32,BRIDGE_PROTOCOL,VERSION)
  self.c.catalog.context=copy.deepcopy(CONTEXT);self.c.catalog.merge(directory(),1000)
  self.c.set_targets({'categoryIds':[],'classIds':[row()['id']]})
 def tearDown(self):self.c.close()
 def check(self):
  self.c.check_session();self.c.tick();return self.c.pending['id']
 def result(self,**extra):
  return {'id':self.c.pending['id'],'context':CONTEXT,'observations':[],'errors':[],'completionReason':'complete',**extra}
 def test_legacy_catalog_requires_exact_previous_round_digest(self):
  self.check()
  self.assertEqual(self.p.samples()[-1]['config']['previousRound'],CONTEXT['round'])
  current={**CONTEXT,'accountKey':'a'*64,'key':'2'*64,'round':'第二轮','previousRoundKey':CONTEXT['key']}
  self.c.receive_result(self.p,self.result(context=current))
  self.assertIn(row()['id'],self.c.catalog.courses)
  self.assertNotIn('previousRoundKey',self.c.catalog.context)
  self.check()
  self.assertNotIn('previousRound',self.p.samples()[-1]['config'])
  # A matching display label or supplied old digest cannot override a known different account.
  other={**current,'key':'3'*64,'accountKey':'b'*64,'previousRoundKey':current['key']}
  self.c.receive_result(self.p,self.result(context=other))
  self.assertFalse(self.c.catalog.courses)
 def test_legacy_mismatched_proof_clears_catalog(self):
  self.check()
  other={**CONTEXT,'accountKey':'a'*64,'key':'2'*64,'round':'第二轮','previousRoundKey':'f'*64}
  self.c.receive_result(self.p,self.result(context=other))
  self.assertFalse(self.c.catalog.courses)
 def test_same_account_new_round_keeps_catalog_but_requires_fresh_scope(self):
  self.c.catalog.context['accountKey']='a'*64
  self.check()
  changed={**self.c.catalog.context,'key':'2'*64,'round':'第二轮'}
  self.c.receive_result(self.p,self.result(context=changed))
  self.assertEqual(self.c.catalog.status,'partial')
  self.assertIn(row()['id'],self.c.catalog.courses)
  self.assertEqual(self.c.targets['resolvedCount'],0)
  self.assertEqual(self.c.session['status'],'valid')
  with self.assertRaises(ValueError): self.c.start()
  self.check()
  self.c.receive_result(self.p,self.result(context={**changed,'term':'2026-2027-2','key':'3'*64}))
  self.assertFalse(self.c.catalog.courses)
  self.assertFalse(self.c.catalog.categories)
 def test_closed_identity_matches_only_full_account_and_term(self):
  self.c.catalog.context['accountKey']='a'*64
  for account,keep in [('a',True),('b',False)]:
   self.check()
   identity={'accountKey':account*64,'accountLabel':'123*****789','term':CONTEXT['term']}
   self.c.receive_result(self.p,self.result(errors=[{'kind':'outside_period'}],identity=identity))
   self.assertEqual(self.c.session['accountLabel'],'123*****789')
   self.assertEqual(bool(self.c.catalog.courses),keep)
   self.assertFalse(self.c.running)
 def test_outside_period_preserves_queue_and_never_retries_or_alarms(self):
  self.check()
  late=self.result()
  self.assertTrue(self.c.receive_result(self.p,self.result(errors=[{'kind':'outside_period'}])))
  self.assertFalse(self.c.receive_result(self.p,late))
  self.assertEqual(self.c.session['status'],'outside_period')
  self.assertIsNone(self.c.session['contextKey'])
  self.assertEqual(self.c.targets['resolvedCount'],1)
  self.assertEqual(self.c.catalog.status,'complete')
  self.assertIsNone(self.c.last_error)
  with self.assertRaises(ValueError): self.c.sync_catalog()
  with self.assertRaises(ValueError): self.c.start()
  self.clock.advance(90);self.c.heartbeat(self.p);self.c.tick()
  self.assertIsNone(self.c.pending)
  self.check();self.c.receive_result(self.p,self.result())
  self.c.start();self.c.tick()
  self.c.receive_result(self.p,self.result(errors=[{'kind':'outside_period'}], observations=[row()]))
  self.assertFalse(self.c.running);self.assertFalse(self.c.alarm['active'])
  self.assertEqual(self.c.targets['resolvedCount'],1)
  self.assertFalse(self.c.observations)
 def test_conflicting_session_notices_never_confirm_a_closed_window(self):
  for kind in ('auth', 'network', 'rate_limit'):
   for reverse in (True, False):
    self.check()
    errors=[{'kind':'outside_period','message':'closed'}, {'kind':kind,'message':'priority'}]
    self.c.receive_result(self.p,self.result(errors=errors[::-1] if reverse else errors))
    self.assertEqual(self.c.session['status'],'expired' if kind=='auth' else 'connection_error')
    self.assertEqual(self.c.session['message'],'priority')
    self.assertEqual(self.c.targets['resolvedCount'],1)
    self.assertIsNone(self.c.pending)
 def test_closed_during_refresh_keeps_targets_and_stops(self):
  self.c.sync_catalog();self.c.tick()
  self.c.receive_result(self.p,self.result(errors=[{'kind':'outside_period'}]))
  self.assertEqual(self.c.activity,'idle');self.assertIsNone(self.c.pending)
  self.assertEqual(self.c.catalog.status,'partial')
  self.assertEqual(self.c.targets['resolvedCount'],1)
 def test_same_identity_check_reuses_catalog_and_draft_without_monitoring(self):
  old=copy.deepcopy(self.c.catalog.courses);self.check()
  self.assertEqual(self.p.samples()[-1]['config']['mode'],'session')
  self.assertTrue(self.c.receive_result(self.p,self.result()))
  self.assertEqual(old,self.c.catalog.courses);self.assertEqual(self.c.targets['resolvedCount'],1)
  self.assertEqual(self.c.session['status'],'valid');self.assertFalse(self.c.running);self.assertEqual(self.c.activity,'idle')
  self.clock.advance(90);self.c.heartbeat(self.p);self.c.tick();self.assertIsNone(self.c.pending)
 def test_changed_identity_drops_old_catalog_and_target_draft(self):
  self.check();self.c.receive_result(self.p,self.result(context={**CONTEXT,'key':'2'*64}))
  self.assertEqual(self.c.catalog.courses,{});self.assertEqual(self.c.targets['resolvedCount'],0)
  self.assertEqual(self.c.session['status'],'valid');self.assertEqual(self.c.catalog.context['key'],'2'*64)
 def test_missing_metadata_is_not_expired_and_draft_is_retained(self):
  self.check();self.c.receive_result(self.p,self.result(errors=[{'kind':'identity','message':'缺少账号标识'}]))
  self.assertEqual(self.c.session['status'],'identity_error');self.assertFalse(self.c.auth_paused)
  self.assertEqual(self.c.targets['resolvedCount'],1);self.assertFalse(self.c.running)
 def test_auth_interruption_preserves_draft_and_same_account_can_resume_explicitly(self):
  self.c.session['status']='valid';self.c.start();self.c.tick()
  self.c.receive_result(self.p,self.result(errors=[{'kind':'auth','message':'需要登录'}]))
  self.assertEqual(self.c.session['status'],'expired');self.assertEqual(self.c.targets['resolvedCount'],1)
  self.check();self.c.receive_result(self.p,self.result());self.assertFalse(self.c.running)
  self.c.start();self.assertTrue(self.c.running)
 def test_cancel_and_timeout_do_not_schedule_checks_again(self):
  self.check();late=self.result();self.c.stop();self.assertFalse(self.c.receive_result(self.p,late))
  self.assertEqual(self.c.targets['resolvedCount'],1)
  self.check();self.clock.advance(61);self.c.heartbeat(self.p);self.c.tick()
  self.assertEqual(self.c.activity,'idle');self.assertEqual(self.c.session['status'],'connection_error')
 def test_old_connector_version_blocks_session_task_even_with_matching_protocol(self):
  self.c.connect(self.p,'a'*32,BRIDGE_PROTOCOL,'2.3.0')
  self.assertFalse(self.c.compatible)
  with self.assertRaises(ValueError):self.c.check_session()
 def test_session_rejects_course_payload_and_stale_response(self):
  self.check();self.c.receive_result(self.p,self.result(observations=[{}]))
  self.assertNotEqual(self.c.session['status'],'valid');self.assertEqual(self.c.targets['resolvedCount'],1)
  self.check();late=self.result();self.clock.advance(61)
  self.assertFalse(self.c.receive_result(self.p,late));self.assertEqual(self.c.activity,'idle')
