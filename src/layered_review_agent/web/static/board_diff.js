/* Diff hunk jumps and editor deep links. */
(function (global) {

  const LRA = (global.LRA = global.LRA || {});

  LRA.createDiffHelpers = function (ctx) {

    const IDEA_EXT = { java: 1, kt: 1, kts: 1 };

    const CURSOR_EXT = {
      py: 1, pyi: 1, pyw: 1, ipynb: 1,
      js: 1, jsx: 1, ts: 1, tsx: 1, mjs: 1, cjs: 1, vue: 1,
    };

    const EDITOR_NAME = { idea: "IDEA", cursor: "Cursor", vscode: "VS Code" };

    function fallbackHunkId(i) {

      const hunks = ctx.artifactFields("code_sequence").hunks || [];
      if (hunks.length) {

        const h = hunks[Math.min(i, hunks.length - 1)] || hunks[0];

        const id = (h && h.hunk_id) || "";
        if (/^H\d+$/.test(id)) return id;
      }

      const preview = ctx.artifactFields("diff_summary").patch_preview || "";

      const patch = (ctx.fullDiff.value && ctx.fullDiff.value.patch) || preview;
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

      const rows = ctx.artifactFields("attention_packet").critical_path_anchors || [];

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

      const fromDiff = (ctx.fullDiff.value && ctx.fullDiff.value.hunks) || [];
      if (fromDiff.length) return fromDiff;

      const fromSummary = ctx.artifactFields("diff_summary").hunks || [];
      if (fromSummary.length) return fromSummary;
      return ctx.artifactFields("code_sequence").hunks || [];
    }

    function hunkLocation(hunkId) {

      const id = hunkId && /^H\d+$/.test(hunkId) ? hunkId : "";
      if (!id || !ctx.detail.value) return null;

      const rec = hunkRecords().find((h) => h && h.hunk_id === id);
      if (!rec || !rec.path) return null;

      const repo = String(ctx.detail.value.card.repo_path || "").replace(/\/+$/, "");

      const rel = String(rec.path).replace(/^\/+/, "");
      if (!repo || !rel || rel.includes("..")) return null;

      const line = Number(rec.new_start) || 1;

      return { path: rel, line, absPath: repo + "/" + rel };
    }

    function repoEditor() {
      return (ctx.detail.value && ctx.detail.value.ide) || (ctx.meta.value && ctx.meta.value.ide) || "cursor";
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
      return Boolean(ctx.detail.value && ctx.detail.value.card.mode === "dirty");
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
      if (!canOpenInIdea() || !ctx.detail.value) return;
      if (!hunkLocation(hunkId)) {
        await ctx.loadFullDiff(ctx.detail.value.card.id);
      }

      const href = editorHref(hunkId);
      if (!href) {
        ctx.error.value = "无法定位到文件行";
        return;
      }

      const a = document.createElement("a");
      a.href = href;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }

    async function jumpToHunk(hunkId) {
      if (!ctx.detail.value) return;

      const box = document.getElementById("full-diff-details");
      if (box && !box.open) box.open = true;
      if (!ctx.fullDiff.value) {
        await ctx.loadFullDiff(ctx.detail.value.card.id);
        await ctx.nextTick();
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

    return {
      fallbackHunkId,
      hunkIdFromMessage,
      pathAnchor,
      flashEl,
      hunkRecords,
      hunkLocation,
      repoEditor,
      editorFor,
      editorHref,
      canOpenInIdea,
      editorButton,
      ideaTitle,
      openInIdea,
      jumpToHunk
    };
  };
})(window);
