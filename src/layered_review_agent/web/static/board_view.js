/* Artifact and briefing accessors bound to the open card. */
(function (global) {

  const LRA = (global.LRA = global.LRA || {});

  LRA.createViewHelpers = function (ctx) {

    function stackBrief() {
      return (ctx.detail.value && ctx.detail.value.stack) || null;
    }

    function userFacingBlast() {
      return artifactFields("attention_packet").user_facing_blast || null;
    }

    function canRetryCodeView() {

      const f = artifactFields("code_sequence");
      return Boolean(f.skipped && f.reason === "build_failed");
    }

    function latestArtifact(kind) {
      if (!ctx.detail.value) return null;

      const arts = ctx.detail.value.artifacts || [];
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
      if (ctx.detail.value && ctx.detail.value.card && ctx.detail.value.card.id === card.id) {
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

    function allCards() {
      return (ctx.columns.value || []).flatMap((col) => col.cards || []);
    }

    function parentCard(card) {
      if (!card) return null;
      const pid = (card.depends_on_card_id || "").trim();
      if (!pid) return null;
      return allCards().find((c) => c.id === pid) || null;
    }

    function parentCandidates() {
      const repo = (ctx.form.value.repo_path || "").trim();
      if (!repo) return [];
      return allCards().filter(
        (c) =>
          (c.repo_path || "").trim() === repo &&
          c.status !== "done" &&
          c.status !== "blocked"
      );
    }

    function parentStatusZh(card) {
      const p = parentCard(card);
      if (!p) return "";
      return STATUS_ZH[p.status] || p.status;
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

    return {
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
      normalizeJudgeItem,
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
      parentStatusZh
    };
  };
})(window);
