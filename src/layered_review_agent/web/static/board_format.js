/* Pure board formatters. No Vue state. */
(function (global) {
  const LRA = (global.LRA = global.LRA || {});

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

  function severityLabel(sev) {
    return (
      { suggestion: "建议", warning: "警告", critical: "critical" }[sev] ||
      "警告"
    );
  }

  function resolutionLabel(res) {
    return { still_open: "仍在", new: "新" }[res] || "";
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

  Object.assign(LRA, {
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
  });
})(window);
