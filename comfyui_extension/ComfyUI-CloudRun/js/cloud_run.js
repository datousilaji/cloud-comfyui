// ComfyUI-CloudRun：本地调试，云端生成。
// 调度服务地址可在浏览器控制台修改：localStorage.setItem("cloudcomfy.url", "http://127.0.0.1:8899")
import { app } from "../../scripts/app.js";

const ORCH = () => localStorage.getItem("cloudcomfy.url") || "http://127.0.0.1:8899";
const STATE_TXT = { none: "无实例·不计费", starting: "启动中·计费中", ready: "运行中·计费中", destroying: "销毁中", destroy_failed: "⚠销毁失败" };

function el(tag, style, text) {
  const e = document.createElement(tag);
  Object.assign(e.style, style || {});
  if (text) e.textContent = text;
  return e;
}

function buildPanel() {
  const box = el("div", {
    position: "fixed", right: "16px", bottom: "16px", zIndex: 10000, background: "#181b22",
    color: "#e6e8ee", border: "1px solid #2a2f3a", borderRadius: "10px", padding: "10px 12px",
    font: "12px/1.5 -apple-system,'PingFang SC',sans-serif", width: "280px", boxShadow: "0 6px 24px rgba(0,0,0,.4)",
  });
  const row = el("div", { display: "flex", gap: "6px" });
  const btn = el("button", { flex: 1, background: "#4f8cff", color: "#fff", border: 0, borderRadius: "6px",
    padding: "8px", fontWeight: 600, cursor: "pointer" }, "☁️ 云端生成");
  const save = el("button", { background: "transparent", color: "#e6e8ee", border: "1px solid #2a2f3a",
    borderRadius: "6px", padding: "8px", cursor: "pointer" }, "存入库");
  const open = el("button", { background: "transparent", color: "#e6e8ee", border: "1px solid #2a2f3a",
    borderRadius: "6px", padding: "8px", cursor: "pointer" }, "面板");
  row.append(btn, save, open);
  const st = el("div", { marginTop: "6px", color: "#8a93a6" }, "调度服务未连接");
  const job = el("div", { marginTop: "4px", color: "#e6a23c", wordBreak: "break-all" });
  box.append(row, st, job);
  document.body.appendChild(box);
  return { btn, save, open, st, job };
}

async function getApiPrompt() {
  const p = await app.graphToPrompt();
  if (!p || !p.output || !Object.keys(p.output).length) throw new Error("画布为空");
  return p.output;
}

async function post(path, body) {
  const r = await fetch(ORCH() + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || `HTTP ${r.status}`);
  return j;
}

app.registerExtension({
  name: "cloudcomfy.CloudRun",
  async setup() {
    const ui = buildPanel();
    let lastJob = null;

    ui.btn.onclick = async () => {
      ui.btn.disabled = true;
      try {
        const title = app.graph?.extra?.workflow_name || document.title.replace(/[-|].*$/, "").trim() || "comfyui";
        const j = await post("/api/jobs/json", { prompt: await getApiPrompt(), name: title });
        lastJob = j.id;
        ui.job.textContent = "已提交：" + j.id + (j.warnings?.length ? "\n⚠ " + j.warnings.join("\n⚠ ") : "");
      } catch (e) {
        alert("提交失败：" + e.message);
      } finally {
        ui.btn.disabled = false;
      }
    };
    ui.save.onclick = async () => {
      const name = prompt("保存到 CloudComfy 工作流库的名称：");
      if (!name) return;
      try { await post("/api/workflows", { name, prompt: await getApiPrompt() }); ui.job.textContent = "已保存：" + name; }
      catch (e) { alert("保存失败：" + e.message); }
    };
    ui.open.onclick = () => window.open(ORCH(), "_blank");

    setInterval(async () => {
      try {
        const s = await (await fetch(ORCH() + "/api/status")).json();
        let t = `实例：${STATE_TXT[s.state] || s.state}`;
        if (s.session_seconds) t += ` · ${Math.floor(s.session_seconds)}s ≈¥${s.session_cost_est.toFixed(3)}`;
        if (s.idle_remaining != null) t += ` · ${Math.ceil(s.idle_remaining)}s后销毁`;
        if (s.phase) t += `\n${s.phase}`;
        ui.st.textContent = t;
        ui.st.style.whiteSpace = "pre-wrap";
        if (lastJob) {
          const j = await (await fetch(ORCH() + "/api/jobs/" + lastJob)).json();
          ui.job.textContent = `[${j.status}] ${j.error || j.phase}`;
          if (j.status === "done" || j.status === "error") lastJob = null;
        }
      } catch {
        ui.st.textContent = "调度服务未连接（python -m cloudcomfy serve）";
      }
    }, 2000);
  },
});
