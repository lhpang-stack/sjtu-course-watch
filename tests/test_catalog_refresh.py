"""Incremental catalog tests: synthetic records only."""
import copy
import unittest
from sjtu_course_watch.catalog import Catalog, cache_signature
from test_product import row, directory, CONTEXT, CATEGORIES

class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.c = Catalog()
        self.c.context = CONTEXT
        self.c.merge(directory(), 1000)

    def reuse(self, item):
        return {"reuse": True, **{k:item[k] for k in ["id", "code", "className", "categoryIds"]},
                "selection": 19, "observedAt": 1001, "queryRefs": {item['categoryIds'][0]: {"courseId":"COURSE", "cxbj":"0", "fxbj":"0"}}}

    def test_refresh_reuses_details_updates_count_and_prunes_removed_members(self):
        self.c.begin_refresh()
        self.assertEqual(len(self.c.courses), 2)
        self.c.merge({"categories":CATEGORIES,"courses":[self.reuse(row())],"completedCategoryIds":["tab-a","tab-b"],"complete":True},1001)
        self.assertEqual(len(self.c.courses),1)
        item=self.c.courses[row()['id']]
        self.assertEqual(item['teachers'],'张老师')
        self.assertEqual(item['selection'],19)
        self.assertEqual(item['displayState'],'unknown')
        self.assertEqual(item['queryRefs']['tab-a']['courseId'],'COURSE')

    def test_detail_time_survives_reuse_restart_and_explicit_refresh(self):
        self.c.merge(directory([{**row(), "detailsAt": 1000}]), 1000)
        self.c.begin_refresh()
        cached = {**self.reuse(row()), "observedAt": 1200, "detailsAt": 1200}
        self.c.merge(directory([cached]), 1200)
        restored = Catalog()
        restored.load(self.c.snapshot())
        item = restored.courses[row()["id"]]
        self.assertEqual(item["observedAt"], 1200)
        self.assertEqual(item["detailsAt"], 1000)
        self.assertTrue(item["detailsReused"])
        restored.begin_refresh()
        restored.merge(directory([{**row(), "teachers":"新教师", "detailsAt":1300}]),1300)
        updated = restored.courses[row()["id"]]
        self.assertFalse(updated["detailsReused"])
        self.assertEqual(updated["teachers"], "新教师")
        self.assertEqual(updated["detailsAt"], 1300)

    def test_legacy_details_do_not_borrow_the_new_count_time(self):
        self.c.begin_refresh()
        self.c.merge(directory([self.reuse(row())]),1001)
        item = self.c.courses[row()["id"]]
        self.assertIsNone(item["detailsAt"])
        self.assertTrue(item["detailsReused"])

    def test_cancelled_or_partial_refresh_does_not_delete_unvisited_category(self):
        self.c.begin_refresh()
        self.c.merge({'categories':CATEGORIES,'courses':[self.reuse(row())]},1001)
        self.assertIn(row(2)['id'],self.c.courses)
        self.assertFalse(self.c.categories['tab-b']['complete'])

    def test_class_can_move_between_categories_without_losing_reusable_details(self):
        self.c.begin_refresh()
        self.c.merge({"categories": CATEGORIES, "completedCategoryIds": ["tab-a"]}, 1001)
        self.assertIn(row()["id"], self.c.courses)
        moved = self.reuse(row(categories=["tab-b"]))
        self.c.merge({"categories": CATEGORIES, "courses": [moved],
                      "completedCategoryIds": ["tab-a","tab-b"], "complete": True}, 1002)
        item = self.c.courses[row()["id"]]
        self.assertEqual(item["categoryIds"], ["tab-b"])
        self.assertEqual(item["teachers"], "张老师")
        self.assertEqual(set(item["queryRefs"]), {"tab-b"})

    def test_cross_category_identity_conflict_does_not_replace_first_class(self):
        self.c.begin_refresh()
        self.c.merge(directory([row()], False), 1001)
        before = self.c.snapshot()
        for key in ("code", "className"):
            changed = {**row(categories=["tab-b"]), key: "changed"}
            with self.assertRaisesRegex(ValueError, "同一教学班"):
                self.c.merge(directory([changed]), 1002)
            self.assertEqual(before, self.c.snapshot())
        self.c.begin_refresh()
        self.c.merge(directory([changed]), 1003)
        self.assertEqual(self.c.courses[row()["id"]]["className"], "changed")

    def test_bad_reuse_identity_is_atomic(self):
        self.c.begin_refresh();before=self.c.snapshot()
        bad=self.reuse(row());bad['className']='changed'
        with self.assertRaises(ValueError):self.c.merge({'categories':CATEGORIES,'courses':[bad]},1001)
        self.assertEqual(before,self.c.snapshot())
        self.assertEqual(self.c.refresh_seen,{})

    def test_changed_refresh_scope_is_rejected_before_pruning(self):
        self.c.begin_refresh()
        self.c.merge(directory([], False), 1001)
        before = self.c.snapshot()
        for categories in ([CATEGORIES[0]], CATEGORIES + [CATEGORIES[0]],
                           [CATEGORIES[0], {"id":"tab-b", "label":"其他类别"}]):
            with self.subTest(categories=categories):
                with self.assertRaises(ValueError):
                    self.c.merge({"categories": categories, "courses": [row()],
                                  "completedCategoryIds": [c["id"] for c in categories],
                                  "complete": True}, 1002)
                self.assertEqual(self.c.snapshot(), before)

    def test_course_must_belong_to_this_sweep_not_just_cached_category(self):
        self.c.begin_refresh()
        before = self.c.snapshot()
        with self.assertRaises(ValueError):
            self.c.merge({"categories": CATEGORIES[:1], "courses": [row(2, ["tab-b"])],
                          "completedCategoryIds": ["tab-a"], "complete": True}, 1001)
        self.assertEqual(self.c.snapshot(), before)

    def test_category_order_can_change_and_explicit_empty_remains_valid(self):
        self.c.begin_refresh()
        self.c.merge(directory([], False), 1001)
        self.c.merge({**directory([]), "categories": list(reversed(CATEGORIES))}, 1002)
        self.assertEqual(self.c.status, "complete")
        self.assertFalse(self.c.courses)

    def test_removed_category_is_pruned_only_on_complete_refresh(self):
        self.c.begin_refresh()
        self.c.merge({'categories':[CATEGORIES[0]],'courses':[self.reuse(row())],'completedCategoryIds':['tab-a'],'complete':True},1001)
        self.assertNotIn('tab-b',self.c.categories)
        self.assertNotIn(row(2)['id'],self.c.courses)

    def test_removed_targets_relaxed_only_for_saved_complete_catalog(self):
        targets = {"categoryIds":["tab-a", "missing"], "classIds":[row(2)["id"], row(3)["id"]]}
        with self.assertRaises(ValueError):
            self.c.resolve(targets)
        draft, selected = self.c.resolve_draft(targets, allow_removed=True)
        self.assertEqual(draft["categoryIds"], ["tab-a"])
        self.assertEqual(draft["classIds"], [row(2)["id"]])
        self.assertEqual(len(selected), 2)
        self.c.begin_refresh()
        with self.assertRaises(ValueError):
            self.c.resolve_draft(targets, allow_removed=True)

    def test_signature_changes_on_identity_but_not_count(self):
        a=row();b={**a,'selection':1};self.assertEqual(cache_signature(a),cache_signature(b))
        self.assertNotEqual(cache_signature(a),cache_signature({**a,'className':'new'}))

class ControllerCacheTests(unittest.TestCase):
    def setUp(self):
        from test_server import Clock, Peer, SilentNotifier
        from sjtu_course_watch.product import ProductController
        from sjtu_course_watch.server import BRIDGE_PROTOCOL
        self.clock=Clock()
        self.controller=ProductController(notifier=SilentNotifier(),clock=self.clock,monotonic=self.clock)
        self.peer=Peer();self.controller.connect(self.peer,'a'*32,BRIDGE_PROTOCOL)
        self.controller.catalog.context=copy.deepcopy(CONTEXT)
        self.controller.catalog.merge(directory(),1000)
    def tearDown(self):self.controller.close()
    def test_refresh_retains_cache_and_accepts_new_account_without_reusing_it(self):
        self.controller.sync_catalog()
        config=self.controller._sample_config()
        self.assertEqual(len(config['cachedClasses']),2)
        self.assertNotIn('expectedContextKey',config)
        self.assertEqual(len(self.controller.catalog.courses),2)
        self.assertTrue(self.controller._accept_context({**CONTEXT,'key':'2'*64}))
        self.assertEqual(len(self.controller.catalog.courses),0)
        self.assertEqual(self.controller._sample_config()['expectedContextKey'],'2'*64)
        self.assertFalse(self.controller._accept_context(CONTEXT),'Cannot switch again within the same task')

    def test_truncated_last_batch_preserves_queue_and_allows_clean_retry(self):
        c = self.controller
        c.set_targets({"categoryIds": [], "classIds": [row(2)["id"]]})
        c.sync_catalog()
        c.tick()
        command = {"id": c.pending["id"], "context": CONTEXT}
        c.receive_progress(self.peer, {**command, "catalog": directory([row()], False)})
        shortened = {"categories": CATEGORIES[:1], "courses": [row()],
                     "completedCategoryIds": ["tab-a"], "complete": True}
        c.receive_result(self.peer, {**command, "catalog": shortened, "completionReason":"complete"})
        self.assertEqual(c.catalog.status, "error")
        self.assertEqual(c.targets["resolvedCount"], 1)
        self.assertIn(row(2)["id"], c.catalog.courses)
        self.assertIsNone(c.pending)
        self.assertFalse(c.running)
        self.assertFalse(c.receive_result(self.peer, {**command, "catalog": directory()}))
        c.acknowledge()
        c.sync_catalog()
        c.tick()
        c.receive_result(self.peer, {"id": c.pending["id"], "context": CONTEXT,
                                     "catalog": shortened, "completionReason": "complete"})
        self.assertEqual(c.catalog.status, "complete")
        self.assertEqual(c.targets["resolvedCount"], 0)

    def test_explicit_detail_refresh_disables_prior_hints(self):
        self.controller.sync_catalog(refresh_details=True)
        self.assertEqual(self.controller._sample_config()['cachedClasses'],{})
        self.assertEqual(len(self.controller.catalog.courses),2)

class CompactStateTests(unittest.TestCase):
    def test_unchanged_catalog_omits_courses_and_mutation_invalidates_version(self):
        from sjtu_course_watch.product import ProductController
        from test_server import SilentNotifier
        c=ProductController(notifier=SilentNotifier())
        try:
            c.catalog.context=copy.deepcopy(CONTEXT);c.catalog.merge(directory(),1000)
            full=c.state();compact=c.state(catalog_version=full['catalogVersion'])
            self.assertNotIn('courses',compact['catalog'])
            self.assertEqual(compact['catalogVersion'],full['catalogVersion'])
            changed=row();changed['teachers']='新老师'
            c.catalog.merge(directory([changed]),1000)
            fresh=c.state(catalog_version=full['catalogVersion'])
            self.assertIn('courses',fresh['catalog']);self.assertNotEqual(fresh['catalogVersion'],full['catalogVersion'])
            c.catalog.context={**CONTEXT,'key':'3'*64}
            self.assertIn('courses',c.state(catalog_version=fresh['catalogVersion'])['catalog'])
        finally:c.close()

    def test_compact_state_version_is_unique_across_process_instances(self):
        from sjtu_course_watch.product import ProductController
        from test_server import SilentNotifier
        a=ProductController(notifier=SilentNotifier());b=ProductController(notifier=SilentNotifier())
        try:self.assertIn('courses',b.state(catalog_version=a.state()['catalogVersion'])['catalog'])
        finally:a.close();b.close()
