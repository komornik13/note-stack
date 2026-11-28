"""Unit tests for notestack.canon, notestack.store and notestack.fmt."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from notestack import fmt  # noqa: E402
from notestack.canon import canonicalize, extract_refs, norm_tags  # noqa: E402
from notestack.store import DEFAULT_TTL_MIN, Store, UserError  # noqa: E402

BOARD = "b1"


def make_store(testcase: unittest.TestCase) -> Store:
    d = tempfile.mkdtemp(prefix="notestack-test-")
    testcase.addCleanup(lambda: _rm_tree(d))
    s = Store(os.path.join(d, "t.db"))
    testcase.addCleanup(s.close)
    return s


def _rm_tree(d: str) -> None:
    import shutil
    shutil.rmtree(d, ignore_errors=True)


def inbox(s: Store, reader: str, n: int = 50, board: str = BOARD):
    picked, remaining = s.take_unread(board, reader, max_notes=n)
    return [note for note, _ in picked], remaining, [r for _, r in picked]


# ---------------------------------------------------------------- canonicalization
class CanonTests(unittest.TestCase):
    def test_address_spellings_collide(self):
        spellings = ["sub_0A1234234", "0xA1234234", "A1234234h", "loc_A1234234",
                     "0xa1234234", "sub_0a1234234", "DWORD_A1234234", "a1234234h"]
        keys = {canonicalize(s).key for s in spellings}
        self.assertEqual(keys, {"0xa1234234"})
        for s in spellings:
            self.assertTrue(canonicalize(s).is_addr, s)

    def test_leading_zeros_do_not_matter(self):
        self.assertEqual(canonicalize("sub_00401000").key, canonicalize("sub_401000").key)
        self.assertEqual(canonicalize("0x0000401000").key, "0x401000")

    def test_names_casefold_and_strip_parens(self):
        keys = {canonicalize(s).key for s in ["CreateFileW", "createfilew", "  CreateFileW() ",
                                              "`CreateFileW`", "CreateFileW\t"]}
        self.assertEqual(keys, {"createfilew"})
        self.assertFalse(canonicalize("CreateFileW").is_addr)

    def test_whitespace_collapses(self):
        self.assertEqual(canonicalize("  foo   bar ").key, "foo bar")

    def test_ida_dummy_names_that_are_not_addresses_stay_names(self):
        for s in ["nullsub_5", "j_sub_401000", "aFooBar", "seg000"]:
            c = canonicalize(s)
            self.assertFalse(c.is_addr, s)
        self.assertNotEqual(canonicalize("j_sub_401000").key, canonicalize("sub_401000").key)

    def test_module_qualified(self):
        c = canonicalize("kernel32.dll!sub_401000")
        self.assertTrue(c.is_addr)
        self.assertEqual(c.key, "kernel32.dll!0x401000")
        self.assertNotEqual(c.key, canonicalize("ntdll.dll!sub_401000").key)

    def test_offset_has_base(self):
        c = canonicalize("sub_401000+0x10")
        self.assertEqual(c.key, "0x401010")
        self.assertEqual(c.base, "0x401000")
        self.assertIsNone(canonicalize("sub_401000+0").base)

    def test_empty_subject_rejected(self):
        with self.assertRaises(ValueError):
            canonicalize("   ")
        with self.assertRaises(ValueError):
            canonicalize("``")

    def test_refs_extracted_from_body(self):
        body = "sub_401000 calls 0x402000 and reads `g_flag`; see loc_403000 and 0x404000"
        refs = extract_refs(body)
        self.assertIn("0x401000", refs)
        self.assertIn("0x402000", refs)
        self.assertIn("0x403000", refs)
        self.assertIn("0x404000", refs)
        self.assertIn("g_flag", refs)

    def test_refs_extracted_for_h_suffix_starting_with_letter(self):
        self.assertIn("0xa1234234", extract_refs("the thunk is A1234234h, not B"))

    def test_small_constants_are_not_refs(self):
        refs = extract_refs("mov eax, 3; cmp ecx, 0x10; ret 8; word 12h")
        self.assertEqual(refs, set())

    def test_norm_tags(self):
        self.assertEqual(norm_tags(["#Crypto", "crypto", " x y "]), ["crypto", "x-y"])


# ---------------------------------------------------------------- validation / post
class PostTests(unittest.TestCase):
    def setUp(self):
        self.s = make_store(self)

    def test_required_fields(self):
        with self.assertRaises(UserError):
            self.s.post(BOARD, "alice", "", "body")
        with self.assertRaises(UserError):
            self.s.post(BOARD, "alice", "sub_401000", "   ")
        with self.assertRaises(UserError):
            self.s.post(BOARD, "", "sub_401000", "body")
        with self.assertRaises(UserError):
            self.s.post(BOARD, "alice", "x" * 201, "body")
        with self.assertRaises(UserError):
            self.s.post(BOARD, "alice", "sub_401000", "x" * 4001)

    def test_kind_and_confidence_normalisation(self):
        r = self.s.post(BOARD, "alice", "sub_401000", "a", kind="fact", confidence="medium")
        n = self.s.query(BOARD, ids=[r["id"]])["notes"][0]
        self.assertEqual((n["kind"], n["confidence"]), ("finding", "med"))
        with self.assertRaises(UserError):
            self.s.post(BOARD, "alice", "sub_401000", "a", kind="gossip")
        with self.assertRaises(UserError):
            self.s.post(BOARD, "alice", "sub_401000", "a", confidence="maybe")

    def test_post_reports_canonical_key(self):
        r = self.s.post(BOARD, "alice", "sub_0A1234234", "getter")
        self.assertEqual(r["skey"], "0xa1234234")
        self.assertTrue(r["is_addr"])
        r2 = self.s.post(BOARD, "bob", "Main", "entry")
        self.assertEqual(r2["skey"], "main")
        self.assertFalse(r2["is_addr"])

    def test_others_lists_other_authors_on_same_subject(self):
        self.s.post(BOARD, "alice", "sub_401000", "getter")
        r = self.s.post(BOARD, "bob", "0x401000", "caller")
        self.assertEqual([o["author"] for o in r["others"]], ["alice"])

    def test_identical_repost_is_deduplicated(self):
        a = self.s.post(BOARD, "alice", "sub_401000", "same text")
        b = self.s.post(BOARD, "alice", "sub_401000", "same text")
        self.assertTrue(b["dup"])
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(self.s.stats(BOARD)["notes"], 1)

    def test_refs_stored_from_subject_body_and_explicit(self):
        r = self.s.post(BOARD, "alice", "sub_401000+0x10", "calls 0x402000 and `g_flag`",
                        refs=["sub_403000"])
        self.assertEqual(set(r["refs"]), {"0x401000", "0x402000", "g_flag", "0x403000"})

    def test_reply_to_must_exist_on_same_board(self):
        with self.assertRaises(UserError):
            self.s.post(BOARD, "bob", "sub_401000", "reply", reply_to=999)
        r = self.s.post("other", "alice", "x", "elsewhere")
        with self.assertRaises(UserError):
            self.s.post(BOARD, "bob", "x", "reply", reply_to=r["id"])

    def test_boards_are_isolated(self):
        self.s.post("b1", "alice", "sub_401000", "one")
        self.s.post("b2", "alice", "sub_401000", "two")
        q = self.s.query("b1", subjects=["sub_401000"])
        self.assertEqual([n["body"] for n in q["notes"]], ["one"])
        self.assertEqual(self.s.stats("b2")["notes"], 1)


# ---------------------------------------------------------------- query
class QueryTests(unittest.TestCase):
    def setUp(self):
        self.s = make_store(self)
        self.a = self.s.post(BOARD, "alice", "sub_0A1234234", "getter returns g_flag==3")
        self.b = self.s.post(BOARD, "bob", "0xA1234234", "confirmed by caller at 0x402000")
        # mentions the subject without having it as its subject
        self.c = self.s.post(BOARD, "carol", "caller", "calls sub_0A1234234 when armed")
        self.d = self.s.post(BOARD, "carol", "unrelated", "nothing to do with it")

    def ids(self, res):
        return {n["id"] for n in res["notes"]}

    def test_subject_query_across_spellings(self):
        for spelling in ["sub_0A1234234", "0xa1234234", "A1234234h", "loc_A1234234"]:
            res = self.s.query(BOARD, subjects=[spelling])
            self.assertEqual(res["keys"], ["0xa1234234"])
            self.assertIn(self.a["id"], self.ids(res), spelling)
            self.assertIn(self.b["id"], self.ids(res), spelling)

    def test_subject_query_includes_notes_that_only_mention_it(self):
        res = self.s.query(BOARD, subjects=["0xa1234234"])
        self.assertIn(self.c["id"], self.ids(res))
        self.assertNotIn(self.d["id"], self.ids(res))

    def test_subject_query_includes_notes_referencing_it_by_other_spelling(self):
        e = self.s.post(BOARD, "dave", "xref", "see `sub_0a1234234` for details")
        res = self.s.query(BOARD, subjects=["0xA1234234"])
        self.assertIn(e["id"], self.ids(res))

    def test_query_newest_first_and_limit(self):
        res = self.s.query(BOARD, subjects=["0xa1234234"], limit=1)
        self.assertEqual(len(res["order"]), 1)
        self.assertEqual(res["order"][0], self.c["id"])  # newest match wins the limit
        self.assertEqual(res["total"], 3)

    def test_filter_by_author_kind_status(self):
        q = self.s.post(BOARD, "bob", "sub_0A1234234", "is g_flag set?", kind="question")
        self.assertIn(q["id"], self.ids(self.s.query(BOARD, kind="question")))
        self.assertEqual({n["author"] for n in self.s.query(BOARD, author="carol")["notes"]},
                         {"carol"})
        self.assertNotIn(q["id"], self.ids(self.s.query(BOARD, status="resolved")))
        with self.assertRaises(UserError):
            self.s.query(BOARD, status="bogus")

    def test_reply_threading_pulls_parent_as_context(self):
        r = self.s.post(BOARD, "bob", "sub_0A1234234", "is it really?", kind="question",
                        reply_to=self.a["id"])
        res = self.s.query(BOARD, ids=[r["id"]])
        by_id = {n["id"]: n for n in res["notes"]}
        self.assertIn(self.a["id"], by_id)
        self.assertTrue(by_id[self.a["id"]].get("_context"))
        self.assertEqual(by_id[r["id"]]["reply_to"], self.a["id"])

    def test_text_search_fts(self):
        if not self.s.fts:
            self.skipTest("FTS5 not available in this sqlite build")
        self.assertIn(self.a["id"], self.ids(self.s.query(BOARD, text="g_flag")))
        self.assertIn(self.a["id"], self.ids(self.s.query(BOARD, text="getter returns")))
        self.assertEqual(self.s.query(BOARD, text="xylophonequux")["notes"], [])

    def test_text_search_like_fallback_matches_fts(self):
        queries = ["g_flag", "getter returns", "caller 402000", "nothing"]
        fts_ids = {q: self.ids(self.s.query(BOARD, text=q)) for q in queries}
        self.s._fts = False
        try:
            for q in queries:
                self.assertEqual(self.ids(self.s.query(BOARD, text=q)), fts_ids[q], q)
            self.assertIn(self.a["id"], self.ids(self.s.query(BOARD, text="g_flag")))
        finally:
            self.s._fts = True

    def test_text_search_address_spelling(self):
        res = self.s.query(BOARD, text="A1234234h")
        self.assertIn(self.a["id"], self.ids(res))
        self.assertIn(self.c["id"], self.ids(res))

    def test_text_search_finds_hex_in_body(self):
        self.assertIn(self.b["id"], self.ids(self.s.query(BOARD, text="0x402000")))

    def test_edited_body_is_reindexed(self):
        self.s.update(BOARD, "alice", self.a["id"], body="now returns zero")
        self.assertNotIn(self.a["id"], self.ids(self.s.query(BOARD, text="g_flag")))
        self.assertIn(self.a["id"], self.ids(self.s.query(BOARD, text="returns zero")))

    def test_overview_contents(self):
        self.s.post(BOARD, "bob", "sub_0A1234234", "why?", kind="question")
        self.s.post(BOARD, "carol", "sub_0A1234234", "watch out", kind="warning")
        self.s.post(BOARD, "carol", "sub_0A1234234", "fix it", kind="todo")
        self.s.claim(BOARD, "alice", "sub_0A1234234", intent="deep dive")
        ov = self.s.overview(BOARD)
        self.assertEqual(ov["total"], 7)
        self.assertEqual(ov["kinds"]["question"], 1)
        self.assertEqual(ov["kinds"]["warning"], 1)
        self.assertEqual(ov["n_questions"], 1)
        self.assertEqual(ov["todos"], 1)
        self.assertEqual(len(ov["warnings"]), 1)
        self.assertEqual(len(ov["claims"]), 1)
        self.assertEqual(ov["claims"][0]["author"], "alice")
        subj = {x["skey"]: x for x in ov["subjects"]}
        self.assertEqual(subj["0xa1234234"]["n"], 5)
        self.assertEqual(subj["0xa1234234"]["authors"], 3)  # alice, bob, carol
        self.assertEqual(ov["n_subjects"], 3)  # 0xa1234234, caller, unrelated
        self.assertTrue(any(a["author"] == "alice" for a in ov["agents"]))

    def test_purge_only_removes_one_board(self):
        self.s.post("other", "alice", "sub_401000", "keep me")
        n = self.s.purge(BOARD)
        self.assertEqual(n, 4)
        self.assertEqual(self.s.stats(BOARD)["notes"], 0)
        self.assertEqual(self.s.stats("other")["notes"], 1)


# ---------------------------------------------------------------- cursors / inbox
class InboxTests(unittest.TestCase):
    def setUp(self):
        self.s = make_store(self)

    def test_inbox_returns_only_others_notes_then_nothing(self):
        self.s.post(BOARD, "alice", "sub_401000", "one")
        self.s.post(BOARD, "alice", "sub_402000", "two")
        notes, remaining, _ = inbox(self.s, "bob")
        self.assertEqual([n["body"] for n in notes], ["one", "two"])
        self.assertEqual(remaining, 0)
        notes, remaining, _ = inbox(self.s, "bob")
        self.assertEqual(notes, [])
        self.assertEqual(remaining, 0)

    def test_own_notes_excluded(self):
        self.s.post(BOARD, "alice", "sub_401000", "mine")
        self.s.post(BOARD, "bob", "sub_401000", "bob's own")
        notes, _, _ = inbox(self.s, "bob")
        self.assertEqual([n["body"] for n in notes], ["mine"])  # alice's, not bob's own
        notes, _, _ = inbox(self.s, "alice")
        self.assertEqual([n["body"] for n in notes], ["bob's own"])

    def test_only_new_notes_after_last_check(self):
        self.s.post(BOARD, "alice", "sub_401000", "first")
        inbox(self.s, "bob")
        self.s.post(BOARD, "alice", "sub_401000", "second")
        self.s.post(BOARD, "carol", "sub_401000", "third")
        notes, _, _ = inbox(self.s, "bob")
        self.assertEqual([n["body"] for n in notes], ["second", "third"])

    def test_newcomer_does_not_get_old_history_but_gets_recent(self):
        old_id = self.s.post(BOARD, "alice", "sub_401000", "ancient")["id"]
        # backdate the old note beyond the join backfill window
        self.s.conn.execute("UPDATE notes SET created_at=? WHERE id=?",
                            (time.time() - 3600, old_id))
        self.s.post(BOARD, "alice", "sub_401000", "recent")
        notes, _, _ = inbox(self.s, "carol")
        self.assertEqual([n["body"] for n in notes], ["recent"])

    def test_priority_notes_first_with_reason(self):
        self.s.claim(BOARD, "bob", "sub_401000")  # bob's interest
        self.s.post(BOARD, "alice", "sub_999999", "unrelated finding")
        self.s.post(BOARD, "alice", "sub_401000", "on bob's subject")
        self.s.post(BOARD, "alice", "sub_888888", "question for everyone", kind="question")
        notes, _, reasons = inbox(self.s, "bob")
        self.assertEqual(notes[0]["body"], "on bob's subject")
        self.assertEqual(reasons[0], "your subject")
        self.assertEqual(notes[1]["body"], "question for everyone")
        self.assertEqual(notes[2]["body"], "unrelated finding")

    def test_mention_of_reader_is_priority(self):
        self.s.post(BOARD, "bob", "sub_1", "bob exists")
        self.s.post(BOARD, "alice", "sub_555555", "plain")
        self.s.post(BOARD, "alice", "sub_666666", "hey @bob look at this")
        notes, _, reasons = inbox(self.s, "bob")
        self.assertEqual(notes[0]["body"], "hey @bob look at this")
        self.assertEqual(reasons[0], "mentions you")

    def test_out_of_order_delivery_does_not_lose_or_repeat(self):
        ids = [self.s.post(BOARD, "alice", f"sub_{i:06x}", f"plain {i}")["id"] for i in range(3)]
        prio_id = self.s.post(BOARD, "carol", "sub_401000", "for bob", kind="warning")["id"]
        self.s.claim(BOARD, "bob", "sub_401000")
        # first delivery: only priority note (warnings are tier 1, plain findings tier 2)
        picked, remaining = self.s.take_unread(BOARD, "bob", max_notes=1, priority_only=True)
        self.assertEqual([n["id"] for n, _ in picked], [prio_id])
        self.assertEqual(remaining, 3)
        delivered = [n["id"] for n, _ in picked]
        while True:
            picked, remaining = self.s.take_unread(BOARD, "bob", max_notes=2)
            if not picked:
                break
            delivered += [n["id"] for n, _ in picked]
        self.assertEqual(sorted(delivered), sorted(ids + [prio_id]))
        self.assertEqual(len(delivered), len(set(delivered)))
        self.assertEqual(inbox(self.s, "bob")[0], [])

    def test_max_notes_paginates(self):
        for i in range(5):
            self.s.post(BOARD, "alice", "sub_401000", f"n{i}")
        first, remaining, _ = inbox(self.s, "bob", n=2)
        self.assertEqual(len(first), 2)
        self.assertEqual(remaining, 3)
        rest, remaining, _ = inbox(self.s, "bob", n=10)
        self.assertEqual(len(rest), 3)
        self.assertEqual(remaining, 0)

    def test_inboxes_are_per_board(self):
        self.s.post("b1", "alice", "x", "one")
        self.s.post("b2", "alice", "x", "two")
        self.assertEqual([n["body"] for n in inbox(self.s, "bob", board="b2")[0]], ["two"])
        self.assertEqual([n["body"] for n in inbox(self.s, "bob", board="b1")[0]], ["one"])

    def test_throttle_suppresses_non_priority_push(self):
        self.s.post(BOARD, "alice", "sub_999999", "plain")
        picked, _ = self.s.take_unread(BOARD, "bob", 5, throttle=("hook:bob", 60))
        self.assertEqual(len(picked), 1)
        self.s.post(BOARD, "alice", "sub_999998", "plain 2")
        picked, remaining = self.s.take_unread(BOARD, "bob", 5, throttle=("hook:bob", 60))
        self.assertEqual(picked, [])
        self.assertEqual(remaining, 1)
        # a note that mentions the reader is a priority and bypasses the throttle
        self.s.post(BOARD, "alice", "sub_999997", "hey @bob urgent")
        picked, _ = self.s.take_unread(BOARD, "bob", 5, throttle=("hook:bob", 60))
        self.assertEqual(len(picked), 2)
        self.assertEqual(picked[0][0]["body"], "hey @bob urgent")

    def test_has_unread_and_cursor_exists_normalise_names(self):
        self.assertFalse(self.s.cursor_exists("B1", "Bob"))
        self.s.post("  B1 ", "alice", "sub_1", "hello")  # board normalises to "b1"
        self.s.touch("B1", "  BOB ")  # creates the cursor (probe is read-only)
        self.assertTrue(self.s.cursor_exists("b1", "bob"))
        self.assertTrue(self.s.has_unread("B1", "  BOB "))
        self.assertTrue(self.s.has_unread("b1", "bob"))
        self.assertFalse(self.s.has_unread("b1", "alice"))  # own note
        self.s.take_unread("B1", "BoB", max_notes=10)
        self.assertTrue(self.s.cursor_exists("b1", "bob"))
        self.assertTrue(self.s.cursor_exists(" B1", "BOB"))
        self.assertFalse(self.s.has_unread("b1", "bob"))

    def test_hook_path_via_and_throttle_still_work(self):
        self.s.post(BOARD, "alice", "sub_1", "plain")
        picked, _ = self.s.take_unread(BOARD, "bob", 5, via="hook", throttle=("hook:bob", 60))
        self.assertEqual(len(picked), 1)
        self.assertEqual(len(self.s.pop_pushed(BOARD, "bob")), 1)
        self.s.post(BOARD, "alice", "sub_1", "later")
        picked, remaining = self.s.take_unread(BOARD, "bob", 5, via="hook",
                                               throttle=("hook:bob", 60))
        self.assertEqual(picked, [])
        self.assertEqual(remaining, 1)

    def test_pop_pushed_returns_hook_deliveries(self):
        self.s.post(BOARD, "alice", "sub_1", "x")
        self.s.take_unread(BOARD, "bob", 5, via="hook")
        self.assertEqual(len(self.s.pop_pushed(BOARD, "bob")), 1)
        self.assertEqual(self.s.pop_pushed(BOARD, "bob"), [])

    def test_watches_add_prioritise_and_dedupe(self):
        new = self.s.add_watches(BOARD, "bob", ["sub_0A1234234", "0xA1234234", "x"])
        self.assertEqual(new, ["0xa1234234", "x"])
        self.s.post(BOARD, "alice", "misc", "unrelated")
        self.s.post(BOARD, "alice", "sub_0A1234234", "watched")
        notes, _, reasons = inbox(self.s, "bob")
        self.assertEqual(notes[0]["body"], "watched")
        self.assertEqual(reasons[0], "your subject")


# ---------------------------------------------------------------- claims
class ClaimTests(unittest.TestCase):
    def setUp(self):
        self.s = make_store(self)

    def expire(self, subject):
        key = canonicalize(subject).key
        self.s.conn.execute("UPDATE claims SET expires_at=? WHERE board=? AND skey=?",
                            (time.time() - 1, BOARD, key))

    def test_claim_then_conflict_reports_holder(self):
        r = self.s.claim(BOARD, "alice", "sub_401000", intent="deep dive")
        self.assertTrue(r["ok"])
        self.assertFalse(r["renewed"])
        c = self.s.claim(BOARD, "bob", "0x401000")
        self.assertFalse(c["ok"])
        self.assertEqual(c["holder"], "alice")
        self.assertEqual(c["intent"], "deep dive")
        self.assertGreater(c["expires_at"], time.time())

    def test_holder_reclaim_renews(self):
        self.s.claim(BOARD, "alice", "sub_401000")
        r = self.s.claim(BOARD, "alice", "sub_401000")
        self.assertTrue(r["ok"])
        self.assertTrue(r["renewed"])

    def test_claim_expires_after_ttl(self):
        self.s.claim(BOARD, "alice", "sub_401000")
        self.expire("sub_401000")
        r = self.s.claim(BOARD, "bob", "sub_401000")
        self.assertTrue(r["ok"])
        self.assertEqual(self.s.active_claims(BOARD, keys=["0x401000"])[0]["author"], "bob")

    def test_ttl_default_and_clamp(self):
        r = self.s.claim(BOARD, "alice", "sub_1", ttl_minutes=100000)
        self.assertLessEqual(r["expires_at"] - time.time(), 240 * 60 + 5)
        r = self.s.claim(BOARD, "alice", "sub_2")
        self.assertAlmostEqual(r["expires_at"] - time.time(), DEFAULT_TTL_MIN * 60, delta=5)
        with self.assertRaises(UserError):
            self.s.claim(BOARD, "alice", "sub_3", ttl_minutes="soon")

    def test_post_by_holder_renews_claim(self):
        self.s.claim(BOARD, "alice", "sub_401000", ttl_minutes=2)
        before = self.s.active_claims(BOARD)[0]["expires_at"]
        self.s.post(BOARD, "alice", "sub_401000", "progress")
        after = self.s.active_claims(BOARD)[0]["expires_at"]
        self.assertGreater(after, before + 60)

    def test_post_by_other_does_not_renew(self):
        self.s.claim(BOARD, "alice", "sub_401000", ttl_minutes=2)
        before = self.s.active_claims(BOARD)[0]["expires_at"]
        r = self.s.post(BOARD, "bob", "sub_401000", "from bob")
        self.assertFalse(r["renewed"])
        self.assertEqual(self.s.active_claims(BOARD)[0]["expires_at"], before)
        self.assertEqual(r["claimed_by"]["author"], "alice")

    def test_release(self):
        self.s.claim(BOARD, "alice", "sub_401000")
        self.assertFalse(self.s.release(BOARD, "bob", "sub_401000"))
        self.assertTrue(self.s.release(BOARD, "alice", "0x401000"))
        self.assertTrue(self.s.claim(BOARD, "bob", "sub_401000")["ok"])

    def test_claiming_watches_the_subject(self):
        self.s.claim(BOARD, "alice", "sub_401000")
        self.s.post(BOARD, "bob", "misc", "stuff")
        self.s.post(BOARD, "bob", "sub_401000", "hello")
        notes, _, reasons = inbox(self.s, "alice")
        self.assertEqual(notes[0]["body"], "hello")
        self.assertEqual(reasons[0], "your subject")


# ---------------------------------------------------------------- update / corrections
class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.s = make_store(self)
        self.f = self.s.post(BOARD, "alice", "sub_401000", "returns 3")

    def test_author_can_edit_body(self):
        r = self.s.update(BOARD, "alice", self.f["id"], body="returns 4")
        self.assertTrue(r["edited"])
        n = self.s.query(BOARD, ids=[self.f["id"]])["notes"][0]
        self.assertEqual(n["body"], "returns 4")
        self.assertIsNotNone(self.s.conn.execute(
            "SELECT updated_at FROM notes WHERE id=?", (self.f["id"],)).fetchone()[0])

    def test_others_cannot_edit_body(self):
        with self.assertRaises(UserError):
            self.s.update(BOARD, "bob", self.f["id"], body="hijack")

    def test_others_cannot_mark_finding_resolved(self):
        with self.assertRaises(UserError):
            self.s.update(BOARD, "bob", self.f["id"], status="resolved")

    def test_others_can_resolve_question_and_todo(self):
        q = self.s.post(BOARD, "alice", "sub_401000", "why?", kind="question")
        t = self.s.post(BOARD, "alice", "sub_401000", "do x", kind="todo")
        self.assertEqual(self.s.update(BOARD, "bob", q["id"], status="resolved")["status"],
                         "resolved")
        self.assertEqual(self.s.update(BOARD, "bob", t["id"], status="RESOLVED")["status"],
                         "resolved")

    def test_others_cannot_supersede(self):
        with self.assertRaises(UserError):
            self.s.update(BOARD, "bob", self.f["id"], status="superseded")

    def test_validation(self):
        with self.assertRaises(UserError):
            self.s.update(BOARD, "alice", self.f["id"])
        with self.assertRaises(UserError):
            self.s.update(BOARD, "alice", self.f["id"], status="weird")
        with self.assertRaises(UserError):
            self.s.update(BOARD, "alice", 99999, body="x")
        with self.assertRaises(UserError):
            self.s.update(BOARD, "alice", "abc", body="x")
        with self.assertRaises(UserError):
            self.s.update(BOARD, "alice", self.f["id"], body="x" * 5000)

    def test_correction_by_same_author_supersedes_parent(self):
        r = self.s.post(BOARD, "alice", "sub_401000", "actually returns 5",
                        kind="correction", reply_to=self.f["id"])
        self.assertTrue(r["superseded_parent"])
        parent = self.s.query(BOARD, ids=[self.f["id"]])["notes"][0]
        self.assertEqual(parent["status"], "superseded")

    def test_correction_by_other_disputes_without_superseding(self):
        r = self.s.post(BOARD, "bob", "sub_401000", "no, it returns 7",
                        kind="correction", reply_to=self.f["id"])
        self.assertFalse(r["superseded_parent"])
        parent = self.s.query(BOARD, ids=[self.f["id"]])["notes"][0]
        self.assertEqual(parent["status"], "open")
        notes = self.s.query(BOARD, ids=[self.f["id"]])["notes"]
        text = fmt.threads(notes, now=time.time())
        self.assertIn("disputed by", text)
        self.assertIn(f"#{r['id']}", text)

    def test_update_is_visible_in_fmt_as_edited(self):
        self.s.update(BOARD, "alice", self.f["id"], body="edited body")
        n = self.s.query(BOARD, ids=[self.f["id"]])["notes"][0]
        self.assertIn("[edited]", fmt.head(n))


# ---------------------------------------------------------------- formatting
class FmtTests(unittest.TestCase):
    def test_head_and_line(self):
        n = {"id": 42, "kind": "finding", "subject": "sub_0A1234234", "author": "B2",
             "confidence": "high", "created_at": time.time() - 180, "reply_to": 40,
             "status": "superseded", "tags": ["x", "y"], "body": "returns 3\nsecond line"}
        h = fmt.head(n, now=time.time())
        self.assertTrue(h.startswith("#42 finding sub_0A1234234 by B2 (high, 3m)"), h)
        self.assertIn("re#40", h)
        self.assertIn("[superseded]", h)
        self.assertIn("tags:x,y", h)
        line = fmt.note_line(n)
        self.assertIn("(high) re#40: returns 3 second line", line)

    def test_ago_units(self):
        now = 1_000_000.0
        self.assertEqual(fmt.ago(now - 5, now), "5s")
        self.assertEqual(fmt.ago(now - 120, now), "2m")
        self.assertEqual(fmt.ago(now - 7200, now), "2h")
        self.assertEqual(fmt.ago(now - 3 * 86400, now), "3d")
        self.assertEqual(fmt.ago(None, now), "-")

    def test_clip(self):
        self.assertEqual(fmt.clip("abcdef", 4), "abc…")
        self.assertEqual(fmt.clip("abc", 4), "abc")

    def test_digest_markers_and_more(self):
        n1 = {"id": 1, "kind": "finding", "subject": "a", "author": "x", "body": "b"}
        n2 = {"id": 2, "kind": "finding", "subject": "a", "author": "y", "body": "c"}
        out = fmt.digest([(n1, "your subject"), (n2, "")], remaining=3, title="T")
        lines = out.splitlines()
        self.assertEqual(lines[0], "T")
        self.assertTrue(lines[1].startswith("* #1"))
        self.assertTrue(lines[2].startswith("- #2"))
        self.assertEqual(lines[3], "+3 more unread (note_inbox)")
        self.assertEqual(fmt.digest([], 0, "T"), "")

    def test_threads_indents_replies_and_orders_roots(self):
        notes = [
            {"id": 1, "kind": "finding", "subject": "s", "author": "a", "body": "root",
             "reply_to": None, "status": "open", "created_at": time.time()},
            {"id": 2, "kind": "question", "subject": "s", "author": "b", "body": "reply",
             "reply_to": 1, "status": "open", "created_at": time.time()},
            {"id": 3, "kind": "finding", "subject": "t", "author": "c", "body": "other",
             "reply_to": None, "status": "open", "created_at": time.time()},
        ]
        out = fmt.threads(notes, order=[3, 1, 2])
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("#3 "))
        self.assertTrue(any(ln.startswith("  ↳ #2") for ln in lines), out)

    def test_claim_line(self):
        cl = {"subject": "sub_1", "author": "bob", "intent": "look", "expires_at": time.time() + 300}
        s = fmt.claim_line(cl)
        self.assertIn("sub_1 → bob", s)
        self.assertIn('"look"', s)


if __name__ == "__main__":
    unittest.main()
