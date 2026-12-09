"""Checks for the vault cap of issue #8. Run: python -m unittest discover tests"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "plugin" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import bootstrap  # noqa: E402
import common  # noqa: E402
import dpctl  # noqa: E402
import drop_read_gate  # noqa: E402

KB = 1024
MB = 1024 * KB
OLD = "11111111-1111-1111-1111-111111111111"
MIDDLE = "33333333-3333-3333-3333-333333333333"
NEW = "22222222-2222-2222-2222-222222222222"


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.project = self.root / "project"
        (self.project / ".claude" / "tmp").mkdir(parents=True)
        self.home = self.root / "home"
        self.home.mkdir()
        self.patch(mock.patch.dict(os.environ,
                                   {"CLAUDE_PROJECT_DIR": str(self.project)}))
        self.patch(mock.patch.object(common, "vault_cap_bytes", lambda: 100 * KB))
        self.vault = common.vault_dir()

    def patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, path, kb, hours_old=0.0):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * (kb * KB))
        self.age(path, hours_old)
        return path

    def age(self, path, hours_old):
        when = time.time() - hours_old * 3600
        os.utime(path, (when, when))

    def size(self):
        return sum(p.stat().st_size for p in self.vault.rglob("*") if p.is_file())

    def link_folder(self, target, link):
        """Makes `link` a link to the folder `target`: a junction on Windows
        and a symbolic link elsewhere. Junctions need no admin rights."""
        Path(link).parent.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(target), str(link))
            else:
                os.symlink(target, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this system does not let the test make a link")

    def link_file(self, target, link):
        Path(link).parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("this system does not let the test make a link")

    def child_env(self):
        """The environment for a script that the test starts. It names no
        installed plugin and no real home folder."""
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CLAUDE")}
        env.update(CLAUDE_PROJECT_DIR=str(self.project),
                   CLAUDE_CONFIG_DIR=str(self.home / ".claude"),
                   HOME=str(self.home), USERPROFILE=str(self.home))
        return env

    def run_script(self, name, *args, event=None):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / name)] + list(args),
            input=json.dumps(event) if event is not None else None,
            text=True, capture_output=True, env=self.child_env(),
            cwd=str(self.project), timeout=120)


def bootstrap_prune(case):
    """Runs the session start prune. The card cache and the system temp
    folder that it also cleans are folders of the test."""
    cards = case.root / "cards"
    systemp = case.root / "systemp"
    systemp.mkdir(exist_ok=True)
    with mock.patch.object(bootstrap, "CARD_CACHE", cards), \
            mock.patch.object(tempfile, "gettempdir", lambda: str(systemp)):
        return bootstrap.prune_old_files()


class VaultCap(VaultCase):
    def test_the_vault_is_in_the_temp_project(self):
        self.assertEqual(common.project_dir(), self.project)

    def test_working_files_count_and_go_oldest_first(self):
        # Issue #8: the cap counts the working files too.
        oldest = self.make(self.vault / "images" / "a.png", 60, hours_old=9)
        older = self.make(self.vault / "drops" / "b.json", 60, hours_old=8)
        newer = self.make(self.vault / "images" / "c.png", 60, hours_old=7)
        talk = self.make(self.vault / NEW / "report.md", 20)
        names, gone = common.vault_trim_all()
        self.assertEqual((names, gone), ([], 2))
        self.assertFalse(oldest.exists())
        self.assertFalse(older.exists())
        self.assertTrue(newer.exists())
        self.assertTrue(talk.exists())
        self.assertLessEqual(self.size(), 100 * KB)

    def test_top_files_count_and_other_top_files_stay(self):
        loose = [self.make(self.vault / ("densepack-reply-%d.txt" % n), 60,
                           hours_old=9 - n) for n in range(3)]
        log = self.make(self.vault / "why-text.log", 5, hours_old=99)
        image = self.make(self.vault / "doctor-test-image.png", 5, hours_old=99)
        outside = self.make(self.project / "notes.txt", 500, hours_old=99)
        common.vault_trim()
        self.assertEqual([p.exists() for p in loose], [False, False, True])
        self.assertTrue(log.exists())
        self.assertTrue(image.exists())
        self.assertTrue(outside.exists())

    def test_files_from_the_last_hour_stay(self):
        fresh = [self.make(self.vault / "images" / ("%d.png" % n), 80)
                 for n in range(3)]
        names, gone = common.vault_trim_all()
        self.assertEqual((names, gone), ([], 0))
        self.assertTrue(all(p.exists() for p in fresh))

    def test_the_folder_passes_count_the_folders_alone(self):
        self.make(self.vault / "images" / "now.png", 150)
        old_talk = self.make(self.vault / OLD / "report.md", 40, hours_old=50)
        new_talk = self.make(self.vault / NEW / "report.md", 40)
        names, gone = common.vault_trim_all()
        self.assertEqual((names, gone), ([], 0))
        self.assertTrue(old_talk.exists())
        self.assertTrue(new_talk.exists())

    def test_folders_go_when_they_are_over_the_cap(self):
        self.make(self.vault / "images" / "old.png", 30, hours_old=5)
        old_talk = self.make(self.vault / OLD / "report.md", 90, hours_old=50)
        new_talk = self.make(self.vault / NEW / "report.md", 90)
        names, gone = common.vault_trim_all()
        self.assertEqual((names, gone), ([OLD], 1))
        self.assertFalse(old_talk.exists())
        self.assertTrue(new_talk.exists())

    def test_vault_trim_returns_the_names_only(self):
        self.make(self.vault / OLD / "report.md", 90, hours_old=50)
        self.make(self.vault / NEW / "report.md", 90)
        self.assertEqual(common.vault_trim(), [OLD])

    def test_the_cap_leaves_the_copies_of_bash_output(self):
        # No Read packs the output of a Bash command again, and a session
        # that resumes within 7 days can still Grep the text. The cap does
        # not count these copies, and only the 7 day prune deletes them.
        text = self.make(self.vault / "images" / "bash-output-abc.txt", 300,
                         hours_old=6 * 24)
        page = self.make(self.vault / "images" /
                         "bash-output-abc.txt-image-1-of-1-DensePack.png", 300,
                         hours_old=6 * 24)
        file_image = self.make(self.vault / "images" / "app.py-DensePack.png",
                               150, hours_old=3)
        talk = self.make(self.vault / NEW / "report.md", 20)
        self.assertEqual([p.name for _t, p, _s in common.vault_work_files()],
                         [file_image.name])
        self.assertEqual(common.vault_trim_all(limit=None), ([], 1))
        self.assertFalse(file_image.exists())
        self.assertEqual([p.exists() for p in (text, page, talk)],
                         [True, True, True])

    def test_the_prune_deletes_the_copies_of_bash_output_after_7_days(self):
        old = self.make(self.vault / "images" / "bash-output-old.txt", 1,
                        hours_old=8 * 24)
        week = self.make(self.vault / "images" / "bash-output-week.txt", 1,
                         hours_old=6 * 24)
        bootstrap_prune(self)
        self.assertFalse(old.exists())
        self.assertTrue(week.exists())

    def test_the_claim_files_stay(self):
        # The claim gives one source file the plain image names.
        claim = self.make(self.vault / "images" / "app.py-claim-DensePack.txt",
                          1, hours_old=9)
        image = self.make(self.vault / "images" / "app.py-DensePack.png", 150,
                          hours_old=8)
        self.assertEqual(common.vault_trim_all(), ([], 1))
        self.assertFalse(image.exists())
        self.assertTrue(claim.exists())

    def test_copies_with_no_session_id_get_a_folder(self):
        source = self.make(self.project / ".claude" / "tmp" / "densepack-brief-x.txt", 1)
        for missing in (None, ""):
            folder = common.keep_copy(missing, texts=[str(source)])
            self.assertEqual(folder, self.vault / "no-session-id")
        self.assertTrue((self.vault / "no-session-id" / source.name).is_file())
        self.assertFalse((self.vault / source.name).exists())

    def test_files_with_a_time_in_the_future_go(self):
        ahead = self.make(self.vault / "images" / "a.png", 300, hours_old=-48)
        self.assertEqual(common.vault_trim_all(), ([], 1))
        self.assertFalse(ahead.exists())

    def test_one_call_deletes_a_limited_number_of_working_files(self):
        # The trim runs inside a hook. The files that the limit leaves do not
        # take the place of a conversation folder.
        files = [self.make(self.vault / "images" / ("%d.png" % n), 100,
                           hours_old=20 - n) for n in range(5)]
        old_talk = self.make(self.vault / OLD / "report.md", 40, hours_old=50)
        new_talk = self.make(self.vault / NEW / "report.md", 40)
        self.assertEqual(common.vault_trim_all(limit=2), ([], 2))
        self.assertEqual([p.exists() for p in files],
                         [False, False, True, True, True])
        self.assertEqual(common.vault_trim_all(limit=2), ([], 2))
        self.assertEqual(common.vault_trim_all(limit=None), ([], 1))
        self.assertEqual([p.exists() for p in files], [False] * 5)
        self.assertTrue(old_talk.exists())
        self.assertTrue(new_talk.exists())


class TrimsAtOnce(VaultCase):
    """Two hooks that finish at the same moment each start a trim."""

    def test_the_trims_run_one_at_a_time(self):
        old = self.make(self.vault / "images" / "a.png", 300, hours_old=9)
        held = common._trim_lock()
        self.assertIsNotNone(held)
        try:
            self.assertEqual(common.vault_trim_all(), (None, 0))
            self.assertEqual(common.vault_trim(), [])
            self.assertTrue(old.exists())
        finally:
            common._trim_unlock(held)
        self.assertEqual(common.vault_trim_all(), ([], 1))
        self.assertFalse(old.exists())

    def test_the_lock_of_a_process_that_stopped_is_free(self):
        old = self.make(self.vault / "images" / "a.png", 300, hours_old=9)
        code = ("import sys, time\n"
                "sys.path.insert(0, %r)\n"
                "import common\n"
                "lock = common._trim_lock()\n"
                "print('held' if lock else 'none', flush=True)\n"
                "time.sleep(120)\n" % str(SCRIPTS))
        other = subprocess.Popen([sys.executable, "-c", code],
                                 env=self.child_env(), cwd=str(self.project),
                                 stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(other.stdout.readline().strip(), "held")
            self.assertEqual(common.vault_trim_all(), (None, 0))
            self.assertTrue(old.exists())
        finally:
            other.kill()
            other.communicate()
        self.assertEqual(common.vault_trim_all(), ([], 1))
        self.assertFalse(old.exists())

    def test_the_trim_gives_the_lock_back(self):
        self.make(self.vault / "images" / "a.png", 300, hours_old=9)
        common.vault_trim_all()
        with mock.patch.object(common, "vault_folders",
                               side_effect=RuntimeError("stop")):
            self.assertRaises(RuntimeError, common.vault_trim_all)
        held = common._trim_lock()
        self.assertIsNotNone(held)
        common._trim_unlock(held)

    def test_no_trim_runs_when_the_lock_file_cannot_be_made(self):
        old = self.make(self.vault / "images" / "a.png", 300, hours_old=9)
        with mock.patch.object(common, "tmp_dir",
                               lambda: self.project / "no" / "such" / "folder"):
            self.assertEqual(common.vault_trim_all(), (None, 0))
        self.assertTrue(old.exists())

    def test_files_that_went_after_the_listing_are_not_counted(self):
        # The listing names 5 working files that are gone at the delete.
        # Without them the vault is under the cap, so the last file stays.
        old_talk = self.make(self.vault / OLD / "report.md", 45, hours_old=50)
        new_talk = self.make(self.vault / NEW / "report.md", 45)
        real = self.make(self.vault / "images" / "real.png", 5, hours_old=8)
        listed = [(time.time() - 9 * 3600, self.vault / "images" / ("%d.png" % n),
                   200 * KB) for n in range(5)]
        listed.append((real.stat().st_mtime, real, 5 * KB))
        with mock.patch.object(common, "vault_work_files", lambda: list(listed)):
            self.assertEqual(common.vault_trim_all(), ([], 0))
        self.assertTrue(real.exists())
        self.assertTrue(old_talk.exists())
        self.assertTrue(new_talk.exists())

    def test_files_that_were_sent_again_after_the_listing_stay(self):
        page = self.make(self.vault / "images" / "a.png", 300)
        listed = [(time.time() - 9 * 3600, page, 300 * KB)]
        with mock.patch.object(common, "vault_work_files", lambda: list(listed)):
            self.assertEqual(common.vault_trim_all(), ([], 0))
        self.assertTrue(page.exists())

    def three_folders(self):
        return [self.make(self.vault / OLD / "report.md", 45, hours_old=50),
                self.make(self.vault / MIDDLE / "report.md", 45, hours_old=40),
                self.make(self.vault / NEW / "report.md", 45)]

    def test_folders_that_went_after_the_listing_are_not_counted(self):
        # 135 KB under a cap of 100 KB: one folder goes, and no more.
        first, second, newest = self.three_folders()
        rmtree = shutil.rmtree

        def gone_at_the_delete(folder, *args, **kwargs):
            rmtree(folder)
            raise FileNotFoundError(str(folder))

        with mock.patch.object(shutil, "rmtree", gone_at_the_delete):
            names, _gone = common.vault_trim_all()
        self.assertEqual(names, [])
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertTrue(newest.exists())

    def in_use(self, stuck):
        """shutil.rmtree that cannot delete the folder `stuck`."""
        rmtree = shutil.rmtree

        def delete(folder, *args, **kwargs):
            if Path(folder).name == stuck:
                raise PermissionError(13, "Access is denied", str(folder))
            rmtree(folder)

        return mock.patch.object(shutil, "rmtree", delete)

    def test_a_folder_that_is_in_use_stays_and_is_not_counted(self):
        # 235 KB under a cap of 100 KB. The oldest folder cannot go. Without
        # its 145 KB the folders are under the cap, so the others stay.
        first, second, newest = self.three_folders()
        self.make(self.vault / OLD / "more.md", 100, hours_old=50)
        with self.in_use(OLD):
            names, _gone = common.vault_trim_all()
        self.assertEqual(names, [])
        self.assertEqual([p.exists() for p in (first, second, newest)],
                         [True, True, True])

    def test_the_folder_pass_goes_on_after_a_folder_that_is_in_use(self):
        first = self.make(self.vault / OLD / "report.md", 45, hours_old=50)
        second = self.make(self.vault / MIDDLE / "report.md", 90, hours_old=40)
        newest = self.make(self.vault / NEW / "report.md", 90)
        with self.in_use(OLD):
            names, _gone = common.vault_trim_all()
        self.assertEqual(names, [MIDDLE])
        self.assertEqual([p.exists() for p in (first, second, newest)],
                         [True, False, True])

    def test_three_commands_at_once_keep_the_folders(self):
        # 3 MB of old working files and 3 folders of 0.2 MB under a cap of
        # 1 MB. The folders alone are under the cap, so they stay.
        for n in range(300):
            self.make(self.vault / "images" / ("%03d.png" % n), 10,
                      hours_old=9)
        talks = [self.make(self.vault / OLD / "report.md", 200, hours_old=50),
                 self.make(self.vault / MIDDLE / "report.md", 200, hours_old=40),
                 self.make(self.vault / NEW / "report.md", 200)]
        command = [sys.executable, str(SCRIPTS / "dpctl.py"), "vault", "1"]
        running = [subprocess.Popen(command, env=self.child_env(),
                                    cwd=str(self.project),
                                    stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
                   for _ in range(3)]
        results = [process.communicate(timeout=120) + (process.returncode,)
                   for process in running]
        for out, err, code in results:
            self.assertEqual(code, 0, err)
            self.assertNotIn("conversation folder(s)", out)
            self.assertNotIn("newest conversation", out)
        self.assertEqual([p.exists() for p in talks], [True, True, True])
        self.assertLessEqual(self.size(), MB)


class VaultLinks(VaultCase):
    """Projects from a clone can contain the vault, or a folder in it, as a
    link to another folder. The trim and the prune delete nothing through
    the link."""

    def outside(self):
        target = self.root / "my-files"
        return target, [
            self.make(target / "photo.png", 300, hours_old=9 * 24),
            self.make(target / "densepack-notes.txt", 300, hours_old=9 * 24),
            self.make(target / "images" / "scan.png", 300, hours_old=9 * 24),
        ]

    def assert_untouched(self, files):
        self.assertEqual(common.vault_work_files(), [])
        self.assertEqual(common.vault_trim_all(), ([], 0))
        bootstrap_prune(self)
        self.assertEqual([p.exists() for p in files], [True] * len(files))

    def test_a_linked_images_folder_is_not_followed(self):
        target, files = self.outside()
        self.link_folder(target, self.vault / "images")
        self.assert_untouched(files)

    def test_a_linked_drops_folder_is_not_followed(self):
        target, files = self.outside()
        self.link_folder(target, self.vault / "drops")
        self.assert_untouched(files)

    def test_a_linked_vault_is_not_followed(self):
        target, files = self.outside()
        self.link_folder(target, self.vault)
        self.assert_untouched(files)

    def test_a_linked_claude_folder_is_not_followed(self):
        target, files = self.outside()
        inside = [self.make(target / "densepack-vault" / "densepack-reply-a.txt",
                            300, hours_old=9 * 24),
                  self.make(target / "densepack-vault" / "images" / "a.png",
                            300, hours_old=9 * 24)]
        shutil.rmtree(self.project / ".claude")
        self.link_folder(target, self.project / ".claude")
        self.assertEqual(common.vault_work_files(), [])
        self.assertEqual(common.vault_trim_all(), (None, 0))
        self.assertEqual([p.exists() for p in files + inside], [True] * 5)

    def test_a_linked_file_is_not_counted_or_deleted(self):
        mine = self.make(self.root / "my-files" / "photo.png", 300, hours_old=99)
        link = self.vault / "images" / "photo.png"
        self.link_file(mine, link)
        self.assertEqual(common.vault_work_files(), [])
        self.assertEqual(common.vault_trim_all(), ([], 0))
        self.assertTrue(os.path.lexists(link))
        self.assertTrue(mine.exists())

    def test_the_prune_keeps_a_linked_file_at_the_top(self):
        mine = self.make(self.root / "my-files" / "notes.txt", 5,
                         hours_old=9 * 24)
        link = self.vault / "densepack-notes.txt"
        self.link_file(mine, link)
        bootstrap_prune(self)
        self.assertTrue(os.path.lexists(link))
        self.assertTrue(mine.exists())


class ReplyFiles(VaultCase):
    def test_the_prune_deletes_old_reply_files(self):
        tmp = self.project / ".claude" / "tmp"
        old_tmp = self.make(tmp / "densepack-reply-a.txt", 1, hours_old=8 * 24)
        new_tmp = self.make(tmp / "densepack-reply-b.txt", 1, hours_old=24)
        old_top = self.make(self.vault / "densepack-reply-a.txt", 1,
                            hours_old=8 * 24)
        new_top = self.make(self.vault / "densepack-reply-b.txt", 1,
                            hours_old=24)
        log = self.make(self.vault / "why-text.log", 1, hours_old=8 * 24)
        hand = self.make(self.vault / "my-notes.txt", 1, hours_old=8 * 24)
        kept = self.make(self.vault / OLD / "densepack-reply-a.txt", 1,
                         hours_old=8 * 24)
        bootstrap_prune(self)
        self.assertFalse(old_tmp.exists())
        self.assertTrue(new_tmp.exists())
        self.assertFalse(old_top.exists())
        self.assertTrue(new_top.exists())
        self.assertTrue(log.exists())
        self.assertTrue(hand.exists())
        self.assertTrue(kept.exists())

    def stop(self, **event):
        event = dict({"hook_event_name": "SubagentStop", "agent_id": "a1b2c3",
                      "agent_type": "Explore", "cwd": str(self.project),
                      "last_assistant_message": "The file has 3 lines."},
                     **event)
        done = self.run_script("subagent_stop.py", event=event)
        self.assertEqual(done.returncode, 0, done.stderr)
        name = "densepack-reply-a1b2c3.txt"
        self.assertTrue((self.project / ".claude" / "tmp" / name).is_file(),
                        done.stderr)
        self.assertFalse((self.vault / name).exists())
        return name

    def test_a_reply_goes_in_the_conversation_folder(self):
        # Issue #8: the vault copy of a reply goes in the conversation
        # folder, which the trim counts.
        name = self.stop(session_id=NEW)
        self.assertTrue((self.vault / NEW / name).is_file())

    def test_the_session_of_the_event_comes_before_the_start_marker(self):
        marker = self.project / ".claude" / "tmp" / "densepack-start-a1b2c3"
        marker.write_text(json.dumps({"at": time.time(), "spawned_by": OLD}),
                          encoding="utf-8")
        name = self.stop(session_id=NEW)
        self.assertTrue((self.vault / NEW / name).is_file())
        self.assertFalse((self.vault / OLD / name).exists())

    def test_a_reply_with_no_session_id_gets_a_folder(self):
        name = self.stop()
        self.assertTrue((self.vault / "no-session-id" / name).is_file())


class SentAgain(VaultCase):
    def test_images_that_are_sent_again_stay_for_an_hour(self):
        # Reads of an unchanged file send the images of the first pack
        # again, so the trim keeps them for one more hour.
        from PIL import Image
        self.patch(mock.patch.object(common, "seal_key", lambda: b"k" * 32))
        source = self.project / "app.py"
        source.write_text("x = 1\n" * 50, encoding="utf-8")
        side = drop_read_gate._sidecar_path(source)
        side.parent.mkdir(parents=True, exist_ok=True)
        pages = []
        for n in (1, 2):
            page = side.parent / ("app.py-image-%d-of-2-DensePack.png" % n)
            Image.new("RGB", (640, 640), "white").save(page)
            pages.append(page)
        drop_read_gate._write_sidecar(
            source, drop_read_gate._source_digest(source), pages[0], pages[1:])
        self.assertTrue(side.is_file())
        for path in [side] + pages:
            self.age(path, 2)
        self.patch(mock.patch.object(common, "vault_cap_bytes", lambda: 0))

        served = drop_read_gate._served_images(source)
        self.assertIsNotNone(served)
        self.assertEqual(served[3], [str(p) for p in pages])
        self.assertEqual(common.vault_trim_all(), ([], 0))
        self.assertTrue(all(p.exists() for p in [side] + pages))

    def test_images_that_are_not_sent_again_go(self):
        page = self.make(self.vault / "images" / "app.py-DensePack.png", 5,
                         hours_old=2)
        self.patch(mock.patch.object(common, "vault_cap_bytes", lambda: 0))
        self.assertEqual(common.vault_trim_all(), ([], 1))
        self.assertFalse(page.exists())


class VaultCommand(VaultCase):
    def test_an_empty_vault(self):
        done = self.run_script("dpctl.py", "vault")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("The vault is empty", done.stdout)

    def test_the_list_counts_the_working_files(self):
        self.make(self.vault / "images" / "a.png", 2 * 1024, hours_old=5)
        self.make(self.vault / NEW / "report.md", 1024)
        done = self.run_script("dpctl.py", "vault")
        self.assertEqual(done.returncode, 0, done.stderr)
        rows = {line.rsplit(None, 2)[0].strip(): line.split()[-2]
                for line in done.stdout.splitlines() if line.endswith(" MB")}
        self.assertEqual(rows.get(NEW), "1.0")
        self.assertEqual(rows.get("working files"), "2.0")
        self.assertEqual(rows.get("TOTAL"), "3.0")

    def test_a_vault_of_working_files_only_is_not_empty(self):
        self.make(self.vault / "images" / "a.png", 2 * 1024, hours_old=5)
        done = self.run_script("dpctl.py", "vault")
        self.assertNotIn("The vault is empty", done.stdout)
        self.assertIn("working files", done.stdout)

    def test_a_lower_cap_names_what_it_deleted(self):
        old = self.make(self.vault / "images" / "a.png", 2 * 1024, hours_old=5)
        old_talk = self.make(self.vault / OLD / "report.md", 1024, hours_old=50)
        new_talk = self.make(self.vault / NEW / "report.md", 1024)
        done = self.run_script("dpctl.py", "vault", "1")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Vault cap set to 1 MB.", done.stdout)
        self.assertIn("Deleted 1 working file(s)", done.stdout)
        self.assertIn("Deleted 1 conversation folder(s): %s." % OLD, done.stdout)
        self.assertFalse(old.exists())
        self.assertFalse(old_talk.exists())
        self.assertTrue(new_talk.exists())

    def test_a_cap_with_room_deletes_nothing(self):
        kept = self.make(self.vault / "images" / "a.png", 2 * 1024, hours_old=5)
        done = self.run_script("dpctl.py", "vault", "50")
        self.assertIn("Nothing deleted.", done.stdout)
        self.assertTrue(kept.exists())

    def test_the_command_names_a_trim_in_another_process(self):
        kept = self.make(self.vault / "images" / "a.png", 2 * 1024, hours_old=5)
        said = io.StringIO()
        with mock.patch.object(dpctl, "vault_trim_all",
                               lambda **_kwargs: (None, 0)), \
                contextlib.redirect_stdout(said):
            self.assertEqual(dpctl.main(["vault", "1"]), 0)
        self.assertIn("Vault cap set to 1 MB.", said.getvalue())
        self.assertIn("No trim ran now", said.getvalue())
        self.assertNotIn("Nothing deleted", said.getvalue())
        self.assertTrue(kept.exists())


if __name__ == "__main__":
    unittest.main()
