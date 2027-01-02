"""Çeviri zincirinin kopmaması: queue-retry (rate limit), queue-nudge (saatlik ağ) ve iş akışı kuralları."""
import glob
import json
import os
import re
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import git_utils  # noqa: E402
import queue_nudge as qn  # noqa: E402
import queue_worker as qw  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")


class FakeGh:
    """gh CLI taklidi: dallar, dal başına status.json, iş akışı başına çalıştırmalar."""

    def __init__(self, statuses, runs=None):
        self.statuses = statuses          # {dal: dict | None}
        self.runs = runs or {}            # {workflow: [{"status":..., "displayTitle":...}]}
        self.dispatched = []

    def __call__(self, *args):
        if args[0] == "api" and args[1].endswith("/branches"):
            return "\n".join(["main", "queue/knh-04", *self.statuses.keys()])
        if args[0] == "api" and "contents/status.json" in args[-1]:
            branch = args[-1].split("ref=", 1)[1]
            status = self.statuses.get(branch)
            if status is None:
                raise RuntimeError("404")
            return json.dumps(status)
        if args[:2] == ("run", "list"):
            workflow = args[args.index("--workflow") + 1]
            return json.dumps(self.runs.get(workflow, []))
        if args[:2] == ("workflow", "run"):
            self.dispatched.append((args[2], args[args.index("-f") + 1]))
            return ""
        raise AssertionError(f"beklenmeyen gh çağrısı: {args}")


RUNNING = {"status": "running", "queue_mode": True}


class QueueNudgeTest(unittest.TestCase):
    def setUp(self):
        os.environ["GITHUB_REPOSITORY"] = "o/eptran"

    def test_kopmus_zincir_dürtülür(self):
        gh = FakeGh({"book/knh-3": RUNNING})
        qn.main(gh)
        self.assertEqual(gh.dispatched, [("queue-worker.yml", "branch=book/knh-3")])

    def test_calisan_ya_da_bekleyen_is_varsa_dokunulmaz(self):
        for workflow, title in (("queue-worker.yml", "queue-worker book/knh-3"),
                                ("queue-retry.yml", "queue-retry book/knh-3 (240 sn)")):
            for state in ("queued", "in_progress", "waiting", "pending"):
                gh = FakeGh({"book/knh-3": RUNNING},
                            {workflow: [{"status": state, "displayTitle": title}]})
                qn.main(gh)
                self.assertEqual(gh.dispatched, [], (workflow, state))

    def test_bitmis_is_ve_baska_dalin_isi_zinciri_canli_saymaz(self):
        gh = FakeGh({"book/knh-1": RUNNING}, {"queue-worker.yml": [
            {"status": "completed", "displayTitle": "queue-worker book/knh-1"},
            {"status": "in_progress", "displayTitle": "queue-worker book/knh-12"},
        ]})
        qn.main(gh)
        self.assertEqual(gh.dispatched, [("queue-worker.yml", "branch=book/knh-1")])

    def test_ceviri_surmuyorsa_ya_da_status_okunamiyorsa_dokunulmaz(self):
        gh = FakeGh({
            "book/a": {"status": "completed", "queue_mode": True},   # review fazı: translate.yml'in işi
            "book/b": {"status": "running"},                         # eski (kuyruksuz) mod
            "book/c": None,                                          # status.json yok
        })
        qn.main(gh)
        self.assertEqual(gh.dispatched, [])

    def test_chain_alive_tam_dal_adiyla_eslesir(self):
        self.assertTrue(qn.chain_alive("book/knh-3", ["queue-retry book/knh-3 (240 sn)"]))
        self.assertFalse(qn.chain_alive("book/knh-1", ["queue-worker book/knh-12"]))
        self.assertFalse(qn.chain_alive("book/knh-3", ["Queue Worker", ""]))


class AfterRunTest(unittest.TestCase):
    """İşçi koşusu yarıda kalınca zincir hemen yeniden başlar (25 Aralık 2026: checkout takıldı, 20 dk'da
    iptal oldu, kitap saatlerce bekledi)."""

    def run_after(self, conclusion="cancelled", minutes=20, status=RUNNING, history=(), active=(), title="queue-worker book/knh-5"):
        gh = FakeGh({"book/knh-5": status}, {
            "queue-worker.yml": [*({"status": s, "displayTitle": t} for s, t in active),
                                 *({"status": "completed", "conclusion": c, "displayTitle": t} for c, t in history)],
        })
        qn.after_run(gh, {"GITHUB_REPOSITORY": "o/eptran", "RUN_TITLE": title, "RUN_CONCLUSION": conclusion,
                          "RUN_STARTED": "2026-12-25T14:01:38Z", "RUN_UPDATED": f"2026-12-25T14:{1 + minutes:02d}:52Z"})
        return gh.dispatched

    START = [("queue-worker.yml", "branch=book/knh-5")]

    def test_zaman_asimi_ve_hata_yeniden_baslatir(self):
        self.assertEqual(self.run_after("cancelled", 20), self.START)
        for conclusion in ("failure", "timed_out", "startup_failure"):
            self.assertEqual(self.run_after(conclusion, 1), self.START, conclusion)

    def test_elle_iptal_edilen_kosu_yeniden_baslamaz(self):
        self.assertEqual(self.run_after("cancelled", 2), [])

    def test_bitmis_ya_da_bilerek_durdurulmus_kitap(self):
        self.assertEqual(self.run_after(status={"status": "completed", "queue_mode": True}), [])
        self.assertEqual(self.run_after(status={**RUNNING, "takilan_parca": {"parca": "3/1", "deneme": 5, "durdu": True}}), [])
        self.assertEqual(self.run_after(status=None), [])

    def test_ust_uste_dusen_kosular_sikis_donguye_girmez(self):
        k = "queue-worker book/knh-5"
        self.assertEqual(self.run_after("failure", 1, history=[("failure", k), ("cancelled", k), ("success", k)]), self.START)
        self.assertEqual(self.run_after("failure", 1, history=[("failure", k), ("cancelled", k), ("failure", k)]), [])
        # Başka kitabın düşen koşuları sayılmaz.
        self.assertEqual(self.run_after("failure", 1, history=[("failure", "queue-worker book/knh-55")] * 5), self.START)

    def test_yerine_yenisi_basladiysa_ikilenmez(self):
        self.assertEqual(self.run_after(active=[("queued", "queue-worker book/knh-5")]), [])

    def test_kitap_dali_degilse_dokunulmaz(self):
        self.assertEqual(self.run_after("failure", 1, title="Queue Worker"), [])
        self.assertEqual(self.run_after("failure", 1, title=""), [])


class TriggerWorkflowTest(unittest.TestCase):
    """Sonraki halkayı tetikleyen çağrı GitHub'ın anlık hatasında zinciri koparmamalı."""

    def trigger(self, *errors):
        calls, waits = [], []
        replies = [types.SimpleNamespace(returncode=1 if e else 0, stderr=e, stdout="") for e in errors]
        with mock.patch.object(git_utils.subprocess, "run", side_effect=lambda cmd, **k: calls.append(cmd) or replies[len(calls) - 1]), \
                mock.patch.object(git_utils.time, "sleep", side_effect=waits.append):
            git_utils.trigger_workflow("queue-worker.yml", branch="book/knh-5")
        self.assertTrue(all(c == ["gh", "workflow", "run", "queue-worker.yml", "-f", "branch=book/knh-5"] for c in calls))
        return len(calls), waits

    def test_anlik_hatada_yeniden_dener(self):
        self.assertEqual(self.trigger(""), (1, []))
        self.assertEqual(self.trigger("HTTP 502: Bad Gateway", "HTTP 403: secondary rate limit", ""), (3, [5, 20]))

    def test_kalici_hatada_ve_sinirda_durur(self):
        self.assertEqual(self.trigger("HTTP 422: Unexpected inputs provided"), (1, []))
        self.assertEqual(self.trigger(*["HTTP 500: x"] * 4), (4, [5, 20, 60]))


class ScheduleRetryTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self._trigger, self._branch = qw.trigger_workflow, qw.current_branch
        qw.trigger_workflow = lambda wf, **inputs: self.calls.append((wf, inputs))
        qw.current_branch = lambda: "book/knh-3"

    def tearDown(self):
        qw.trigger_workflow, qw.current_branch = self._trigger, self._branch

    def test_kilitte_queue_retry_tetiklenir(self):
        qw._schedule_retry(1481, "bu parça bu run'da çevrilemedi")
        self.assertEqual(self.calls, [("queue-retry.yml", {"branch": "book/knh-3", "wait_seconds": "1481"})])

    def test_bozuk_bekleme_sifira_iner(self):
        qw._schedule_retry("abc", "NER yapılamadı")
        qw._schedule_retry(None, "x")
        qw._schedule_retry(-5, "x")
        self.assertEqual([c[1]["wait_seconds"] for c in self.calls], ["0", "0", "0"])

    def test_kilit_yakalanan_her_yer_yeniden_denemeye_baglanir(self):
        src = open(os.path.join(ROOT, "scripts", "queue_worker.py"), encoding="utf-8").read()
        blocks = re.findall(r"except gc\.AllKeysLockedError as e:\n(.*?)\n\s*return", src, re.S)
        self.assertEqual(len(blocks), 4, "hafıza, NER, çeviri ve ertelenen gözden geçirme: dört yer")
        for block in blocks:
            self.assertIn("_schedule_retry(e.wait_seconds", block)


def _workflow(name):
    with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as f:
        return f.read()


class WorkflowRulesTest(unittest.TestCase):
    def test_girdiler_run_betigine_dogrudan_girmez(self):
        # ${{ inputs.* }} yalnızca run-name, concurrency grubu ve env değerlerinde olabilir;
        # run: betiğine doğrudan yazılırsa kabuk enjeksiyonuna açılır.
        for name in ("queue-retry.yml", "queue-nudge.yml"):
            for line in _workflow(name).splitlines():
                if "${{ inputs." in line:
                    self.assertRegex(line.strip(), r"^(run-name|group|[A-Z_]+):", f"{name}: {line.strip()}")

    def test_queue_worker_run_basliginda_dal_adi(self):
        self.assertIn("run-name: queue-worker ${{ inputs.branch }}", _workflow("queue-worker.yml"))

    def test_queue_retry_yalnizca_book_dallari_ve_sayisal_bekleme(self):
        text = _workflow("queue-retry.yml")
        self.assertIn("if: startsWith(inputs.branch, 'book/')", text)
        self.assertIn('[[ "$WAIT" =~ ^[0-9]{1,6}$ ]]', text)
        self.assertIn('[[ "$BRANCH" =~ ^book/[A-Za-z0-9._-]+$ ]]', text)
        self.assertIn("cancel-in-progress: true", text)

    def test_cron_dakika_basinda_degil(self):
        for name in ("translate.yml", "queue-nudge.yml"):
            crons = re.findall(r'cron:\s*"([^"]+)"', _workflow(name))
            self.assertTrue(crons, name)
            for cron in crons:
                self.assertNotEqual(cron.split()[0], "0", f"{name}: {cron}")

    def test_depoyu_indiren_her_is_akisi_takilan_aktarimi_keser(self):
        for path in glob.glob(os.path.join(WORKFLOWS, "*.yml")):
            text = _workflow(os.path.basename(path))
            if "actions/checkout" in text:
                self.assertRegex(text, r'(?m)^env:\n  GIT_HTTP_LOW_SPEED_LIMIT: "1000"\n  GIT_HTTP_LOW_SPEED_TIME: "60"$', path)

    def test_isci_yarida_kalinca_restart_calisir(self):
        text = _workflow("notify-failures.yml")
        self.assertIn('- "Queue Worker"', text)
        self.assertIn("startsWith(github.event.workflow_run.path, '.github/workflows/queue-worker.yml')", text)
        self.assertIn("python3 scripts/queue_nudge.py --after-run", text)

    def test_zinciri_tetikleyen_adimlar_uygulama_tokeni_kullanir(self):
        # GITHUB_TOKEN'la tetiklenen koşu bitince workflow_run olayı üretmez: düşerse notify-failures.yml ne
        # haber verir ne de zinciri yeniden başlatır (27 Aralık 2026'da zincir böyle 1,5 saat durdu).
        # pending-books.yml'i izleyen bir workflow_run yok; onu GITHUB_TOKEN'la tetiklemek serbest.
        try:
            import yaml
        except ImportError:
            self.skipTest("pyyaml yok")
        dispatch = re.compile(r"gh workflow run (?!pending-books\.yml)|queue_nudge\.py|start_next_queue\.py"
                              r"|queue_worker\.py|translate\.py|review\.py")
        covered = set()
        for path in sorted(glob.glob(os.path.join(WORKFLOWS, "*.yml"))):
            name = os.path.basename(path)
            data = yaml.safe_load(_workflow(name))
            for job_name, job in (data.get("jobs") or {}).items():
                ids = []
                for step in job.get("steps") or []:
                    code = "\n".join(line for line in (step.get("run") or "").splitlines()
                                     if not line.lstrip().startswith("#"))
                    if dispatch.search(code):
                        env = {**(data.get("env") or {}), **(job.get("env") or {}), **(step.get("env") or {})}
                        where = f"{name} / {job_name} / {step.get('name')}"
                        self.assertIn("steps.app-token.outputs.token", str(env.get("GH_TOKEN", "")), where)
                        self.assertIn("app-token", ids, f"{where}: token adımı bu adımdan önce gelmeli")
                        covered.add(name)
                    if step.get("id"):
                        ids.append(step["id"])
        # Güvenlik ağlarının hepsi gerçekten tarandı mı (desen bir gün hiçbir şeyi yakalamaz olmasın).
        self.assertLessEqual({"queue-retry.yml", "queue-nudge.yml", "notify-failures.yml",
                              "start-next-on-pr-open.yml", "delete-merged-book-branch.yml"}, covered)

    def test_isci_checkout_takilirsa_ikinci_kez_dener(self):
        # Checkout arada bir hiç çıktı vermeden takılıyor (25 ve 27 Aralık 2026). Zaman aşımı adımı "failure"
        # yapar, continue-on-error işi sürdürür; artıklar temizlenir, ikinci deneme aynı ayarlarla sıfırdan başlar.
        try:
            import yaml
        except ImportError:
            self.skipTest("pyyaml yok")
        steps = yaml.safe_load(_workflow("queue-worker.yml"))["jobs"]["work"]["steps"]
        names = [s.get("name") for s in steps]
        i, j, k = (names.index(n) for n in ("Checkout", "Takılan checkout'u temizle", "Checkout (ikinci deneme)"))
        self.assertEqual((j, k), (i + 1, i + 2))
        first, clean, second = steps[i], steps[j], steps[k]
        self.assertEqual(first.get("id"), "checkout")
        self.assertIs(first.get("continue-on-error"), True)
        self.assertEqual((first["uses"], first["with"]), (second["uses"], second["with"]))
        for step in (clean, second):
            self.assertEqual(step.get("if"), "steps.checkout.outcome != 'success'")
        # Runner adım süresini tamsayı okur (0.1 → 0 = sınırsız). Toplam eski tek denemenin 6 dk'sını aşmasın.
        for step in (first, second):
            self.assertIsInstance(step["timeout-minutes"], int)
            self.assertGreaterEqual(step["timeout-minutes"], 1)
        self.assertLessEqual(first["timeout-minutes"] + second["timeout-minutes"], 6)
        # Süreç adıyla (-x) eşlenir; -f komut satırına bakar ve bu betiği çalıştıran kabuğu da öldürebilir.
        self.assertIn('pkill -9 -x "git|git-remote-http"', clean["run"])
        self.assertNotIn("pkill -9 -f", clean["run"])

    def test_yaml_yuklenir(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("pyyaml yok")
        for name in ("queue-retry.yml", "queue-nudge.yml", "queue-worker.yml", "translate.yml", "notify-failures.yml"):
            data = yaml.safe_load(_workflow(name))
            self.assertIn("jobs", data, name)


if __name__ == "__main__":
    unittest.main()
