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

    async function renderMermaid() {
      const nodes = document.querySelectorAll(".mermaid-wrap .mermaid");
      if (!nodes.length || !window.mermaid) return;
      try {
        await window.mermaid.run({ nodes });
      } catch (_) {
        /* mermaid parse errors are non-fatal */
      }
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

    function cardTitle(id) {
      for (const col of columns.value) {
        const found = (col.cards || []).find((c) => c.id === id);
        if (found) return found.title || id;
      }
      return id;
    }

    const fmt = window.LRA;
    const view = fmt.createViewHelpers({ detail, columns, form });
    const {
      stackBrief,
      userFacingBlast,
      canRetryCodeView,
      latestArtifact,
      artifactFields,
      artifactOther,
      hasMore,
      similarHelpers,
      changeMap,
      volumeHint,
      readGuide,
      contractItems,
      testGapsAll,
      testGapMisses,
      changeScope,
      scopeLayers,
      repoRules,
      judgeItems,
      openJudgeItems,
      resolvedJudgeItems,
      judgeStanceZh,
      judgeStanceOf,
      finishReviewLabel,
      riskJev,
      omittedFiles,
      hasBriefing,
      mechEmpty,
      parentCard,
      parentCandidates,
      parentStatusZh,
    } = view;
    const diffUi = fmt.createDiffHelpers({
      detail,
      fullDiff,
      meta,
      error,
      loadFullDiff,
      nextTick,
      artifactFields,
    });
    const {
      hunkIdFromMessage,
      pathAnchor,
      jumpToHunk,
      canOpenInIdea,
      editorButton,
      ideaTitle,
      openInIdea,
    } = diffUi;
    const {
      canKnowledgeOk,
      knowledgeOkHint,
      coverageClass,
      recitationStatusClass,
      codeViewSkipReason,
      canRun,
      canBlock,
      riskClass,
      pretty,
      extOf,
      shortenPath,
      formatEvent,
      diffLineClass,
      diffLines,
      severityLabel,
      resolutionLabel,
      storyParts,
    } = fmt;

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
