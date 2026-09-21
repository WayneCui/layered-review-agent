const { createApp, ref, onMounted, onUnmounted, nextTick } = Vue;

createApp({
  setup() {
    const columns = ref([]);
    const patterns = ref([]);
    const meta = ref({ llm_enabled: false, max_loc: 400, default_repo: "", ide: "cursor" });
    const busy = ref(false);
    const error = ref("");
    const detail = ref(null);
    const fullDiff = ref(null);
    const diffLoading = ref(false);
    const drawerFull = ref(false);
    const mapZoom = ref(false);
    const checklist = ref({});
    const recitationTranscript = ref("");
    const specDraft = ref("");
    const motivationDraft = ref("");
    const rollbackDraft = ref("");
    const titleDraft = ref("");
    const branches = ref([]);
    const commits = ref([]);
    const commitsLoading = ref(false);
    const sameRef = ref(false);
    const form = ref({
      repo_path: "",
      mode: "branch",
      base_ref: "main",
      head_ref: "",
      commit_sha: "",
      acceptance_criteria: "",
      spec_mode: "shared",
      title: "",
      depends_on_card_id: "",
    });
    let timer = null;

    async function api(path, opts) {
      const res = await fetch(path, {
        headers: { "Content-Type": "application/json" },
        ...opts,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || res.statusText || "request failed");
      }
      return data;
    }

    async function loadBranches() {
      if (!form.value.repo_path) return;
      error.value = "";
      try {
        const data = await api(
          `/api/git/branches?repo_path=${encodeURIComponent(form.value.repo_path)}`
        );
        branches.value = data.branches || [];
        if (branches.value.length) {
          if (!branches.value.includes(form.value.base_ref)) {
            form.value.base_ref = branches.value[0];
          }
          if (!form.value.head_ref || !branches.value.includes(form.value.head_ref)) {
            // Prefer a non-base branch if available
            form.value.head_ref =
              branches.value.find((b) => b !== form.value.base_ref) ||
              branches.value[0];
          }
          await loadCommits();
        }
      } catch (e) {
        error.value = String(e.message || e);
        branches.value = [];
        commits.value = [];
      }
    }

    async function loadCommits() {
      form.value.commit_sha = "";
      commits.value = [];
      sameRef.value = false;
      if (form.value.mode !== "branch" || !form.value.repo_path) return;
      if (!form.value.base_ref || !form.value.head_ref) return;
      commitsLoading.value = true;
      error.value = "";
      try {
        const q = new URLSearchParams({
          repo_path: form.value.repo_path,
          base_ref: form.value.base_ref,
          head_ref: form.value.head_ref,
          limit: "100",
        });
        const data = await api(`/api/git/commits?${q}`);
        commits.value = data.commits || [];
        sameRef.value = Boolean(data.same_ref);
        await fillSpecFromCommit();
      } catch (e) {
        error.value = String(e.message || e);
        commits.value = [];
        sameRef.value = false;
      } finally {
        commitsLoading.value = false;
      }
    }

    async function onRepoChange() {
      branches.value = [];
      commits.value = [];
      form.value.commit_sha = "";
      try {
        if (form.value.repo_path) {
          localStorage.setItem("lra.repo_path", form.value.repo_path);
        } else {
          localStorage.removeItem("lra.repo_path");
        }
      } catch (_) {
        /* ignore */
      }
      if (form.value.mode === "branch" && form.value.repo_path) {
        await loadBranches();
      }
      await refresh();
    }

    async function onModeChange() {
      form.value.commit_sha = "";
      commits.value = [];
      if (form.value.mode === "branch" && form.value.repo_path) {
        await loadBranches();
      }
    }

    async function fillSpecFromCommit() {
      if (form.value.spec_mode !== "per_commit") return;
      if (!form.value.repo_path || !form.value.commit_sha) {
        form.value.acceptance_criteria = "";
        return;
      }
      try {
        const q = new URLSearchParams({
          repo_path: form.value.repo_path,
          sha: form.value.commit_sha,
        });
        const data = await api(`/api/git/commit-message?${q}`);
        form.value.acceptance_criteria = data.spec || "";
      } catch (e) {
        error.value = String(e.message || e);
      }
    }

    async function importCard() {
      busy.value = true;
      error.value = "";
      try {
        const body = {
          repo_path: form.value.repo_path,
          mode: form.value.mode,
          acceptance_criteria: form.value.acceptance_criteria,
          spec_mode: form.value.spec_mode || "shared",
        };
        if ((form.value.title || "").trim()) {
          body.title = form.value.title.trim();
        }
        if (form.value.mode === "branch") {
          body.base_ref = form.value.base_ref || null;
          body.head_ref = form.value.head_ref || "HEAD";
          if (form.value.commit_sha) {
            body.commit_sha = form.value.commit_sha;
          }
        }
        if (form.value.depends_on_card_id) {
          body.depends_on_card_id = form.value.depends_on_card_id;
        }
        await api("/api/cards/import", {
          method: "POST",
          body: JSON.stringify(body),
        });
        await refresh();
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    async function importBatch() {
      if (!form.value.repo_path || !form.value.head_ref) return;
      busy.value = true;
      error.value = "";
      try {
        const body = {
          repo_path: form.value.repo_path,
          base_ref: form.value.base_ref || null,
          head_ref: form.value.head_ref,
          start_sha: form.value.commit_sha || null,
          acceptance_criteria: form.value.acceptance_criteria,
          spec_mode: form.value.spec_mode || "shared",
          auto_run: true,
        };
        const res = await api("/api/cards/import-batch", {
          method: "POST",
          body: JSON.stringify(body),
        });
        if (!res.count) {
          error.value = res.message || "范围内没有可导入的 commit";
        }
        await refresh();
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    async function refresh() {
      try {
        const repo = (form.value.repo_path || "").trim();
        const path = repo
          ? `/api/board?repo_path=${encodeURIComponent(repo)}`
          : "/api/board";
        const board = await api(path);
        columns.value = board.columns || [];
        patterns.value = board.patterns || [];
        if (detail.value) {
          const ids = new Set(
            columns.value.flatMap((col) => (col.cards || []).map((c) => c.id))
          );
          if (!ids.has(detail.value.card.id)) detail.value = null;
        }
        error.value = "";
      } catch (e) {
        error.value = String(e.message || e);
      }
    }

    async function loadMeta() {
      try {
        meta.value = await api("/api/meta");
        const bound = (meta.value.default_repo || "").trim();
        if (bound) {
          form.value.repo_path = bound;
          try {
            localStorage.setItem("lra.repo_path", bound);
          } catch (_) {
            /* ignore */
          }
        }
      } catch (_) {
        /* ignore */
      }
    }

    async function runCard(id) {
      busy.value = true;
      error.value = "";
      try {
        await api(`/api/cards/${id}/run`, { method: "POST", body: "{}" });
        await refresh();
        if (detail.value && detail.value.card.id === id) {
          await openCard(id);
        }
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    async function rerunL4(id) {
      busy.value = true;
      error.value = "";
      try {
        await api(`/api/cards/${id}/rerun-l4`, { method: "POST", body: "{}" });
        await refresh();
        if (detail.value && detail.value.card.id === id) {
          await openCard(id);
        }
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    async function advance(id, action) {
      busy.value = true;
      error.value = "";
      try {
        await api(`/api/cards/${id}/advance`, {
          method: "POST",
          body: JSON.stringify({ action, note: "" }),
        });
        await refresh();
        if (detail.value && detail.value.card.id === id) {
          await openCard(id);
        }
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    async function deleteCard(id) {
      const title = (columns.value || [])
        .flatMap((c) => c.cards || [])
        .concat(detail.value && detail.value.card ? [detail.value.card] : [])
        .find((c) => c && c.id === id);
      const label = (title && title.title) || id;
      if (!window.confirm("删除卡片「" + label + "」？产物一并去掉，不可恢复。")) {
        return;
      }
      busy.value = true;
      error.value = "";
      try {
        await api(`/api/cards/${id}`, { method: "DELETE" });
        if (detail.value && detail.value.card.id === id) detail.value = null;
        await refresh();
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    async function blockCard(id) {
      const reason = window.prompt("阻断原因", "manual block");
      if (!reason) return;
      busy.value = true;
      try {
        await api(`/api/cards/${id}/block`, {
          method: "POST",
          body: JSON.stringify({ reason }),
        });
        await refresh();
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    async function openCard(id) {
      try {
        detail.value = await api(`/api/cards/${id}`);
        checklist.value = detail.value.checklist || {};
        specDraft.value = (detail.value.card && detail.value.card.acceptance_criteria) || "";
        motivationDraft.value = (detail.value.card && detail.value.card.change_motivation) || "";
        rollbackDraft.value = (detail.value.card && detail.value.card.rollback_plan) || "";
        titleDraft.value = (detail.value.card && detail.value.card.title) || "";
        const rec = latestArtifact("recitation_notes");
        recitationTranscript.value =
          (rec && rec.payload && rec.payload.transcript) || "";
        fullDiff.value = null;
        drawerFull.value = false;
        mapZoom.value = false;
        await nextTick();
        await renderMermaid();
      } catch (e) {
        error.value = String(e.message || e);
      }
    }

    function titleUnchanged() {
      const now = (titleDraft.value || "").trim();
      const saved = ((detail.value && detail.value.card.title) || "").trim();
      return now === saved;
    }

    async function saveTitle() {
      if (!detail.value) return;
      busy.value = true;
      error.value = "";
      try {
        const id = detail.value.card.id;
        detail.value = await api(`/api/cards/${id}/title`, {
          method: "POST",
          body: JSON.stringify({ title: titleDraft.value }),
        });
        titleDraft.value = (detail.value.card && detail.value.card.title) || "";
        await refresh();
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    function specUnchanged() {
      const now = (specDraft.value || "").trim();
      const saved = ((detail.value && detail.value.card.acceptance_criteria) || "").trim();
      return now === saved;
    }

    async function saveSpec() {
      if (!detail.value) return;
      busy.value = true;
      error.value = "";
      try {
        const id = detail.value.card.id;
        detail.value = await api(`/api/cards/${id}/spec`, {
          method: "POST",
          body: JSON.stringify({ acceptance_criteria: specDraft.value }),
        });
        specDraft.value = (detail.value.card && detail.value.card.acceptance_criteria) || "";
        await refresh();
        await nextTick();
        await renderMermaid();
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    function releaseContextUnchanged() {
      const card = detail.value && detail.value.card;
      if (!card) return true;
      return (
        (motivationDraft.value || "").trim() === (card.change_motivation || "").trim() &&
        (rollbackDraft.value || "").trim() === (card.rollback_plan || "").trim()
      );
    }

    async function saveReleaseContext() {
      if (!detail.value) return;
      busy.value = true;
      error.value = "";
      try {
        const id = detail.value.card.id;
        detail.value = await api(`/api/cards/${id}/release-context`, {
          method: "POST",
          body: JSON.stringify({
            change_motivation: motivationDraft.value,
            rollback_plan: rollbackDraft.value,
          }),
        });
        motivationDraft.value = (detail.value.card && detail.value.card.change_motivation) || "";
        rollbackDraft.value = (detail.value.card && detail.value.card.rollback_plan) || "";
        await refresh();
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    function canKnowledgeOk(card) {
      if (!card || card.status !== "l5_knowledge") return false;
      const tier = card.risk_tier || "R1";
      const motivation = (card.change_motivation || "").trim();
      const rollback = (card.rollback_plan || "").trim();
      if (["R2", "R3"].includes(tier) && !motivation) return false;
      if (["R1", "R2", "R3"].includes(tier) && !rollback) return false;
      return true;
    }

    function knowledgeOkHint(card) {
      if (!card) return "";
      const tier = card.risk_tier || "R1";
      const motivation = (card.change_motivation || "").trim();
      const rollback = (card.rollback_plan || "").trim();
      if (["R2", "R3"].includes(tier) && !motivation) {
        return "R2/R3 须先保存变更动机";
      }
      if (["R1", "R2", "R3"].includes(tier) && !rollback) {
        return "须先保存安全回滚方案";
      }
      return "";
    }

    function allCards() {
      return (columns.value || []).flatMap((col) => col.cards || []);
    }

    function parentCard(card) {
      if (!card) return null;
      const pid = (card.depends_on_card_id || "").trim();
      if (!pid) return null;
      return allCards().find((c) => c.id === pid) || null;
    }

    function parentCandidates() {
      const repo = (form.value.repo_path || "").trim();
      if (!repo) return [];
      return allCards().filter(
        (c) =>
          (c.repo_path || "").trim() === repo &&
          c.status !== "done" &&
          c.status !== "blocked"
      );
    }

    const STATUS_ZH = {
      inbox: "收件箱",
      l1_gate: "L1 闸门",
      l2_intent: "L2 意图",
      l3_risk: "L3 风险",
      l4_review: "L4 精读",
      waiting_human: "待人工",
      l5_knowledge: "L5 确认",
      done: "完成",
      blocked: "已阻断",
    };

    function parentStatusZh(card) {
      const p = parentCard(card);
      if (!p) return "";
      return STATUS_ZH[p.status] || p.status;
    }

    function stackBrief() {
      return (detail.value && detail.value.stack) || null;
    }

    function userFacingBlast() {
      return artifactFields("attention_packet").user_facing_blast || null;
    }

    async function toggleCheck(section, idx) {
      if (!detail.value) return;
      const cardId = detail.value.card.id;
      const arr = checklist.value[section] || [];
      const next = !arr[idx];
      const res = await api(`/api/cards/${cardId}/checklist`, {
        method: "POST",
        body: JSON.stringify({ section, item_idx: idx, checked: next }),
      });
      checklist.value = res.checklist || {};
    }

    function toggleDrawerFull() {
      drawerFull.value = !drawerFull.value;
    }

    async function loadFullDiff(id) {
      diffLoading.value = true;
      error.value = "";
      try {
        fullDiff.value = await api(`/api/cards/${id}/diff`);
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        diffLoading.value = false;
      }
    }

    async function organizeRecitation() {
      if (!detail.value) return;
      const text = (recitationTranscript.value || "").trim();
      if (!text) return;
      busy.value = true;
      error.value = "";
      try {
        const res = await api(`/api/cards/${detail.value.card.id}/recitation`, {
          method: "POST",
          body: JSON.stringify({ transcript: text }),
        });
        detail.value.artifacts = res.artifacts || detail.value.artifacts;
        if (res.recitation && res.recitation.transcript) {
          recitationTranscript.value = res.recitation.transcript;
        }
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    function coverageClass(status) {
      if (status === "hit") return "ok";
      if (status === "happy_path_only") return "warn";
      return "bad";
    }

    function recitationStatusClass(status) {
      if (status === "covered") return "ok";
      if (status === "partial") return "warn";
      return "bad";
    }

    async function renderMermaid() {
      const nodes = document.querySelectorAll(".mermaid-wrap .mermaid");
      if (!nodes.length || !window.mermaid) return;
      try {
        await window.mermaid.run({ nodes });
      } catch (_) {
        /* mermaid parse errors are non-fatal */
      }
    }

    function canRetryCodeView() {
      const f = artifactFields("code_sequence");
      return Boolean(f.skipped && f.reason === "build_failed");
    }

    async function retryCodeView() {
      if (!detail.value) return;
      busy.value = true;
      error.value = "";
      try {
        const id = detail.value.card.id;
        detail.value = await api(`/api/cards/${id}/code-view/retry`, {
          method: "POST",
          body: "{}",
        });
        await refresh();
        await nextTick();
        await renderMermaid();
      } catch (e) {
        error.value = String(e.message || e);
      } finally {
        busy.value = false;
      }
    }

    function codeViewSkipReason(reason) {
      return (
        {
          disabled: "配置已关闭 code_view",
          r0_skip: "R0 自动放行，不画图",
          r1_short_path: "R1 且关键路径过短",
          build_failed: "生成失败（不影响评审）",
        }[reason] || reason || "已跳过"
      );
    }

    function canRun(card) {
      return [
        "inbox",
        "l1_gate",
        "l2_intent",
        "l3_risk",
        "l4_review",
        "blocked",
      ].includes(card.status);
    }

    function canBlock(card) {
      return !["done", "blocked"].includes(card.status);
    }

    function riskClass(card) {
      const t = (card.risk_tier || "").toLowerCase();
      return t ? t : "";
    }

    function pretty(obj) {
      return JSON.stringify(obj, null, 2);
    }

    function latestArtifact(kind) {
      if (!detail.value) return null;
      const arts = detail.value.artifacts || [];
      for (let i = arts.length - 1; i >= 0; i--) {
        if (arts[i].kind === kind) return arts[i];
      }
      return null;
    }

    function artifactFields(kind) {
      const a = latestArtifact(kind);
      return a && a.payload ? a.payload : {};
    }

    function artifactOther(kind, keys) {
      const a = latestArtifact(kind);
      if (!a || !a.payload) return {};
      const out = {};
      for (const k of Object.keys(a.payload)) {
        if (!keys.includes(k)) out[k] = a.payload[k];
      }
      return out;
    }

    function hasMore(kind, keys) {
      const other = artifactOther(kind, keys);
      return Object.keys(other).length > 0;
    }

    function extOf(f) {
      const p = (f || "").split("/").pop() || "";
      const i = p.lastIndexOf(".");
      return i > 0 ? p.slice(i + 1) : "(dir)";
    }

    function shortenPath(f) {
      if (!f) return f;
      const parts = f.split("/");
      if (parts.length <= 2) return f;
      return "…/" + parts.slice(-2).join("/");
    }

    function formatEvent(e) {
      const parts = [];
      if (e.from_status && e.to_status) {
        parts.push(`${e.from_status} → ${e.to_status}`);
      } else {
        parts.push(e.event_type);
      }
      if (e.message) parts.push(e.message);
      return parts.join(" · ");
    }

    function diffLineClass(line) {
      if (line.startsWith("+++") || line.startsWith("---")) return "diff-meta";
      if (line.startsWith("+")) return "diff-add";
      if (line.startsWith("-")) return "diff-del";
      if (/^@@ -\d+/.test(line)) return "diff-hunk";
      if (line.startsWith("diff --git")) return "diff-file";
      if (
        line.startsWith("index ") ||
        line.startsWith("new file") ||
        line.startsWith("deleted file") ||
        line.startsWith("similarity index") ||
        line.startsWith("rename ") ||
        line.startsWith("Binary files")
      )
        return "diff-meta";
      return "diff-context";
    }

    function diffLines(patch) {
      let n = 0;
      return (patch || "").split("\n").map((text, i) => {
        let hunkId = "";
        if (/^@@ -\d+/.test(text)) {
          n += 1;
          hunkId = "H" + n;
        }
        return { i, text, cls: diffLineClass(text), hunkId };
      });
    }

    function fallbackHunkId(i) {
      const hunks = artifactFields("code_sequence").hunks || [];
      if (hunks.length) {
        const h = hunks[Math.min(i, hunks.length - 1)] || hunks[0];
        const id = (h && h.hunk_id) || "";
        if (/^H\d+$/.test(id)) return id;
      }
      const preview = artifactFields("diff_summary").patch_preview || "";
      const patch = (fullDiff.value && fullDiff.value.patch) || preview;
      let n = 0;
      for (const line of (patch || "").split("\n")) {
        if (/^@@ -\d+/.test(line)) n += 1;
      }
      if (n > 0) return "H" + Math.min(i + 1, n);
      return "H" + (i + 1);
    }

    function hunkIdFromMessage(msg, i) {
      const id = (msg && msg.hunk_id) || "";
      if (/^H\d+$/.test(id)) return id;
      return fallbackHunkId(i);
    }

    function pathAnchor(i) {
      const rows = artifactFields("attention_packet").critical_path_anchors || [];
      const id = rows[i] && rows[i].hunk_id;
      if (/^H\d+$/.test(id || "")) return id;
      return fallbackHunkId(i);
    }

    function flashEl(el) {
      if (!el) return;
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      el.classList.remove("hunk-flash");
      void el.offsetWidth;
      el.classList.add("hunk-flash");
    }

    function hunkRecords() {
      const fromDiff = (fullDiff.value && fullDiff.value.hunks) || [];
      if (fromDiff.length) return fromDiff;
      const fromSummary = artifactFields("diff_summary").hunks || [];
      if (fromSummary.length) return fromSummary;
      return artifactFields("code_sequence").hunks || [];
    }

    function hunkLocation(hunkId) {
      const id = hunkId && /^H\d+$/.test(hunkId) ? hunkId : "";
      if (!id || !detail.value) return null;
      const rec = hunkRecords().find((h) => h && h.hunk_id === id);
      if (!rec || !rec.path) return null;
      const repo = String(detail.value.card.repo_path || "").replace(/\/+$/, "");
      const rel = String(rec.path).replace(/^\/+/, "");
      if (!repo || !rel || rel.includes("..")) return null;
      const line = Number(rec.new_start) || 1;
      return { path: rel, line, absPath: repo + "/" + rel };
    }

    const IDEA_EXT = { java: 1, kt: 1, kts: 1 };
    const CURSOR_EXT = {
      py: 1, pyi: 1, pyw: 1, ipynb: 1,
      js: 1, jsx: 1, ts: 1, tsx: 1, mjs: 1, cjs: 1, vue: 1,
    };
    const EDITOR_NAME = { idea: "IDEA", cursor: "Cursor", vscode: "VS Code" };

    function repoEditor() {
      return (detail.value && detail.value.ide) || (meta.value && meta.value.ide) || "cursor";
    }

    function editorFor(relPath) {
      const parts = String(relPath || "").split(".");
      const ext = parts.length > 1 ? parts.pop().toLowerCase() : "";
      if (IDEA_EXT[ext]) return "idea";
      if (CURSOR_EXT[ext]) return "cursor";
      return repoEditor();
    }

    function editorHref(hunkId) {
      const loc = hunkLocation(hunkId);
      if (!loc) return "";
      const ed = editorFor(loc.path);
      if (ed === "idea") {
        return "idea://open?file=" + encodeURI(loc.absPath) + "&line=" + loc.line;
      }
      return ed + "://file/" + encodeURI(loc.absPath) + ":" + loc.line;
    }

    function canOpenInIdea() {
      return Boolean(detail.value && detail.value.card.mode === "dirty");
    }

    function editorButton(hunkId) {
      const loc = hunkLocation(hunkId);
      const ed = editorFor(loc ? loc.path : "");
      return EDITOR_NAME[ed] || "Cursor";
    }

    function ideaTitle(hunkId) {
      const loc = hunkLocation(hunkId);
      const where = loc ? loc.path + ":" + loc.line : "";
      const name = editorButton(hunkId);
      if (!canOpenInIdea()) {
        return "仅 dirty / 工作区卡片可打开 " + name + (where ? " · " + where : "");
      }
      return where ? "在 " + name + " 打开 " + where : "在 " + name + " 打开";
    }

    async function openInIdea(hunkId) {
      if (!canOpenInIdea() || !detail.value) return;
      if (!hunkLocation(hunkId)) {
        await loadFullDiff(detail.value.card.id);
      }
      const href = editorHref(hunkId);
      if (!href) {
        error.value = "无法定位到文件行";
        return;
      }
      const a = document.createElement("a");
      a.href = href;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }

    async function jumpToHunk(hunkId) {
      if (!detail.value) return;
      const box = document.getElementById("full-diff-details");
      if (box && !box.open) box.open = true;
      if (!fullDiff.value) {
        await loadFullDiff(detail.value.card.id);
        await nextTick();
      }
      const wanted = hunkId && /^H\d+$/.test(hunkId) ? hunkId : "H1";
      let target = document.getElementById("hunk-" + wanted);
      if (!target) {
        const nodes = document.querySelectorAll(".diff-full .diff-hunk");
        const n = parseInt(wanted.slice(1), 10) - 1;
        target = nodes[n] || nodes[0] || null;
      }
      flashEl(target);
    }

    function similarHelpers() {
      const f = artifactFields("mech_findings");
      if ((f.similar_capability || []).length) return f.similar_capability;
      return f.duplicate_helpers || [];
    }

    function changeMap() {
      return artifactFields("mech_findings").locate || null;
    }

    function volumeHint() {
      const v = artifactFields("mech_findings").volume;
      if (!v || v.skipped) return null;
      return v;
    }

    function readGuide() {
      return artifactFields("mech_findings").guide || null;
    }

    function contractItems() {
      const c = artifactFields("mech_findings").contracts || {};
      if (c.skipped) return [];
      return c.items || [];
    }

    function testGapsAll() {
      const t = artifactFields("mech_findings").test_gaps || {};
      if (t.skipped) return [];
      return t.items || [];
    }

    function testGapMisses() {
      return testGapsAll().filter((g) => g && g.status === "miss");
    }

    function changeScope() {
      const fromMech = artifactFields("mech_findings").scope;
      const fromDiff = artifactFields("diff_summary").scope;
      const s = fromMech && !fromMech.skipped ? fromMech : fromDiff;
      return s && !s.skipped ? s : fromDiff || null;
    }

    function scopeLayers() {
      const s = changeScope();
      const paths = (s && s.paths) || {};
      const labels = {
        committed: "已提交",
        staged: "已暂存",
        unstaged: "未暂存",
        untracked: "未跟踪",
      };
      return ["committed", "staged", "unstaged", "untracked"]
        .map((key) => ({
          key,
          label: labels[key],
          files: paths[key] || [],
        }))
        .filter((row) => row.files.length);
    }

    function repoRules() {
      const fromMech = artifactFields("mech_findings").repo_rules;
      const fromPacket = artifactFields("attention_packet").repo_rules;
      const fromIntent = artifactFields("intent_report").repo_rules;
      const raw = fromMech || fromPacket || fromIntent || null;
      if (!raw || raw.skipped) return raw;
      return raw;
    }

    function judgeItems() {
      const rows = artifactFields("attention_packet").human_must_judge || [];
      return rows.map(normalizeJudgeItem).filter(Boolean);
    }

    function normalizeJudgeItem(raw) {
      if (typeof raw === "string") {
        const text = raw.trim();
        if (!text) return null;
        return { text, severity: "warning", source: "llm", resolution: "open" };
      }
      if (!raw || typeof raw !== "object") return null;
      const text = String(raw.text || "").trim();
      if (!text) return null;
      const sev = ["suggestion", "warning", "critical"].includes(raw.severity)
        ? raw.severity
        : "warning";
      const res = ["open", "still_open", "likely_fixed", "new"].includes(raw.resolution)
        ? raw.resolution
        : "open";
      return {
        text,
        severity: sev,
        source: raw.source || "llm",
        resolution: res,
        id: raw.id,
      };
    }

    function openJudgeItems() {
      return judgeItems()
        .filter((h) => h.resolution !== "likely_fixed")
        .slice(0, 5);
    }

    function resolvedJudgeItems() {
      return judgeItems().filter((h) => h.resolution === "likely_fixed");
    }

    function judgeStanceZh() {
      const p = artifactFields("attention_packet");
      return p.judge_stance_zh || "";
    }

    function judgeStanceOf(card) {
      if (detail.value && detail.value.card && detail.value.card.id === card.id) {
        return artifactFields("attention_packet").judge_stance || "";
      }
      return "";
    }

    function finishReviewLabel(card) {
      const stance = judgeStanceOf(card);
      if (stance === "has_critical") return "有 critical，确认后再过";
      if (stance === "has_warning") return "带着意见通过";
      return "完成精读";
    }

    function severityLabel(sev) {
      return (
        { suggestion: "建议", warning: "警告", critical: "critical" }[sev] ||
        "警告"
      );
    }

    function resolutionLabel(res) {
      return { still_open: "仍在", new: "新" }[res] || "";
    }

    function riskJev() {
      const j = artifactFields("risk_report").jev || {};
      return j;
    }

    function omittedFiles() {
      const fromPacket = artifactFields("attention_packet").omitted_files || [];
      const fromIntent = artifactFields("intent_report").omitted_files || [];
      const out = [];
      const seen = new Set();
      for (const f of [...fromPacket, ...fromIntent]) {
        const s = String(f || "").trim();
        if (!s || seen.has(s)) continue;
        seen.add(s);
        out.push(s);
      }
      return out;
    }

    function hasBriefing() {
      const scope = artifactFields("diff_summary").scope;
      return Boolean(
        latestArtifact("mech_findings") ||
          latestArtifact("attention_packet") ||
          latestArtifact("intent_report") ||
          (scope && !scope.skipped)
      );
    }

    async function openMapZoom() {
      mapZoom.value = true;
      await nextTick();
      await renderMermaid();
    }

    async function openFullDiff() {
      if (!detail.value) return;
      const box = document.getElementById("full-diff-details");
      if (box && !box.open) box.open = true;
      // also open the parent Diff summary details if collapsed
      const fold = box && box.closest("details.section-fold");
      if (fold && !fold.open) fold.open = true;
      await loadFullDiff(detail.value.card.id);
      await nextTick();
      box && box.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }

    async function onCodeViewToggle(ev) {
      if (ev && ev.target && ev.target.open) {
        await nextTick();
        await renderMermaid();
      }
    }

    function mechEmpty() {
      const f = artifactFields("mech_findings");
      return (
        !(f.unresolved_calls || []).length &&
        !(f.unresolved_imports || []).length &&
        !(f.blast_radius || []).length &&
        !similarHelpers().length &&
        !(f.suspicious_calls || []).length &&
        !testGapsAll().length
      );
    }

    function storyParts(text) {
      const s = String(text || "");
      const re = /\(?\b(H\d+)\b\)?/g;
      const parts = [];
      let last = 0;
      let m;
      while ((m = re.exec(s))) {
        if (m.index > last) parts.push({ text: s.slice(last, m.index) });
        parts.push({ hunk_id: m[1] });
        last = m.index + m[0].length;
      }
      if (last < s.length) parts.push({ text: s.slice(last) });
      if (!parts.length && s) parts.push({ text: s });
      return parts;
    }

    function cardTitle(id) {
      for (const col of columns.value) {
        const found = (col.cards || []).find((c) => c.id === id);
        if (found) return found.title || id;
      }
      return id;
    }

    onMounted(async () => {
      if (window.mermaid) {
        window.mermaid.initialize({
          startOnLoad: false,
          theme: "neutral",
          securityLevel: "strict",
        });
      }
      try {
        const saved = localStorage.getItem("lra.repo_path");
        if (saved && !form.value.repo_path) form.value.repo_path = saved;
      } catch (_) {
        /* ignore */
      }
      await loadMeta();
      if (form.value.mode === "branch" && form.value.repo_path) {
        await loadBranches();
      }
      await refresh();
      timer = setInterval(refresh, 3000);
    });
    onUnmounted(() => {
      if (timer) clearInterval(timer);
    });

    return {
      columns,
      patterns,
      meta,
      busy,
      error,
      detail,
      fullDiff,
      diffLoading,
      drawerFull,
      mapZoom,
      checklist,
      recitationTranscript,
      specDraft,
      motivationDraft,
      rollbackDraft,
      branches,
      commits,
      sameRef,
      commitsLoading,
      form,
      refresh,
      importCard,
      importBatch,
      loadBranches,
      loadCommits,
      onRepoChange,
      onModeChange,
      fillSpecFromCommit,
      runCard,
      rerunL4,
      advance,
      blockCard,
      deleteCard,
      openCard,
      loadFullDiff,
      toggleDrawerFull,
      toggleCheck,
      diffLineClass,
      diffLines,
      hunkIdFromMessage,
      pathAnchor,
      jumpToHunk,
      canOpenInIdea,
      editorButton,
      ideaTitle,
      openInIdea,
      similarHelpers,
      changeMap,
      readGuide,
      contractItems,
      testGapsAll,
      testGapMisses,
      volumeHint,
      changeScope,
      scopeLayers,
      repoRules,
      judgeItems,
      openJudgeItems,
      resolvedJudgeItems,
      judgeStanceZh,
      judgeStanceOf,
      finishReviewLabel,
      severityLabel,
      resolutionLabel,
      riskJev,
      omittedFiles,
      hasBriefing,
      openFullDiff,
      openMapZoom,
      onCodeViewToggle,
      mechEmpty,
      coverageClass,
      canRun,
      canBlock,
      riskClass,
      cardTitle,
      storyParts,
      pretty,
      latestArtifact,
      artifactFields,
      artifactOther,
      hasMore,
      extOf,
      shortenPath,
      formatEvent,
      codeViewSkipReason,
      canRetryCodeView,
      retryCodeView,
      organizeRecitation,
      saveSpec,
      specUnchanged,
      saveReleaseContext,
      releaseContextUnchanged,
      canKnowledgeOk,
      knowledgeOkHint,
      stackBrief,
      parentCard,
      parentCandidates,
      parentStatusZh,
      userFacingBlast,
      titleDraft,
      titleUnchanged,
      saveTitle,
      recitationStatusClass,
    };
  },
}).mount("#app");
