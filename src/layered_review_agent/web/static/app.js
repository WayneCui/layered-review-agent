const { createApp, ref, onMounted, onUnmounted } = Vue;

createApp({
  setup() {
    const columns = ref([]);
    const meta = ref({ llm_enabled: false, max_loc: 400 });
    const busy = ref(false);
    const error = ref("");
    const detail = ref(null);
    const fullDiff = ref(null);
    const diffLoading = ref(false);
    const drawerFull = ref(false);
    const checklist = ref({});
    const form = ref({
      repo_path: "",
      mode: "dirty",
      base_ref: "main",
      head_ref: "HEAD",
      acceptance_criteria: "",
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

    async function refresh() {
      try {
        const board = await api("/api/board");
        columns.value = board.columns || [];
        error.value = "";
      } catch (e) {
        error.value = String(e.message || e);
      }
    }

    async function loadMeta() {
      try {
        meta.value = await api("/api/meta");
      } catch (_) {
        /* ignore */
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
        };
        if (form.value.mode === "branch") {
          body.base_ref = form.value.base_ref || null;
          body.head_ref = form.value.head_ref || "HEAD";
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
        fullDiff.value = null;
        drawerFull.value = false;
      } catch (e) {
        error.value = String(e.message || e);
      }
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

    function canRun(card) {
      return ["inbox", "l1_gate", "l2_intent", "l3_risk", "l4_review"].includes(
        card.status
      );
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
      if (line.startsWith("@@")) return "diff-hunk";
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
      return (patch || "").split("\n").map((text, i) => ({
        i,
        text,
        cls: diffLineClass(text),
      }));
    }

    onMounted(async () => {
      await loadMeta();
      await refresh();
      timer = setInterval(refresh, 3000);
    });
    onUnmounted(() => {
      if (timer) clearInterval(timer);
    });

    return {
      columns,
      meta,
      busy,
      error,
      detail,
      fullDiff,
      diffLoading,
      drawerFull,
      checklist,
      form,
      refresh,
      importCard,
      runCard,
      advance,
      blockCard,
      openCard,
      loadFullDiff,
      toggleDrawerFull,
      toggleCheck,
      diffLineClass,
      diffLines,
      canRun,
      canBlock,
      riskClass,
      pretty,
      latestArtifact,
      artifactFields,
      artifactOther,
      hasMore,
      extOf,
      shortenPath,
      formatEvent,
    };
  },
}).mount("#app");
