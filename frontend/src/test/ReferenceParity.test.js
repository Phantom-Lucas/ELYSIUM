import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { runInNewContext } from "node:vm";
import { createHash } from "node:crypto";
import { describe, expect, it, vi } from "vitest";
import { createElement } from "react";
import { fireEvent, render, waitFor } from "@testing-library/react";
import App from "../App";
import { createReferenceView } from "../reference/view.js";

// The original reference is local-only; public checkouts use the generated assets.
const referencePath = resolve("../ref/ELYSIUM.html");
const hasReference = existsSync(referencePath);
const html = hasReference ? readFileSync(referencePath, "utf8") : "";
const script = hasReference ? html.match(/<script>([\s\S]*?)<\/script>/)[1] : "";
const hash = (value) =>
  createHash("sha256").update(value).digest("hex");

function original(width) {
  const doc = document.implementation.createHTMLDocument();
  doc.documentElement.innerHTML = html;
  const math = Object.create(Math);
  math.random = () => 0.25;
  runInNewContext(script, {
    document: doc,
    window: { addEventListener() {} },
    Math: math,
    Event,
    FormData,
    ResizeObserver: class {
      constructor(callback) {this.callback = callback;}
      observe() {
        this.callback([{ contentRect: { width } }]);
      }
    },
  });
  const root = doc.getElementById("elysium-prototype");
  function click(selector) {
    const button = root.querySelector(selector);
    if (!button) throw new Error("Reference selector missing: " + selector);
    button.click();
  }
  return { root, click };
}

describe.skipIf(!hasReference)("与用户提供的完整 HTML 逐页一致", () => {
  it.runIf(!!process.env.ELYSIUM_RUNTIME_CONTEXT)("后端的原稿示例数据经应用控制器渲染后仍与原稿一致", async () => {
    const context = JSON.parse(readFileSync(process.env.ELYSIUM_RUNTIME_CONTEXT, "utf8"));
    vi.spyOn(Math, "random").mockReturnValue(0.25);
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback) {this.callback = callback;}
      observe() {this.callback([{contentRect: {width: 1280}}]);}
      disconnect() {}
    });
    vi.stubGlobal("fetch", vi.fn(async (input) => {
      const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
      const value = {"/me": context.user, "/capabilities": context.capabilities, "/library": context.library, "/suggested-queue": context.queue}[path];
      if (!value) throw new Error("Unexpected runtime verification request: " + path);
      return new Response(JSON.stringify(value), {headers: {"Content-Type": "application/json"}});
    }));
    const mounted = render(createElement(App));
    const root = mounted.container.querySelector("#elysium-prototype");
    await waitFor(() => expect(root.querySelector(".el-tools h2")?.textContent).toMatch(/所有游戏\s*\(24\)/));
    const reference = original(1280);
    // The user's requested additions/removals are verified separately. All
    // remaining reference structure and styles must still match exactly.
    const withoutRequestedChanges = element => {
      const clone = element.cloneNode(true);
      clone.querySelectorAll('.el-footer, [data-extension]').forEach(node => node.remove());
      clone.querySelectorAll('[data-reserved]').forEach(node => {node.removeAttribute('title'); node.removeAttribute('data-reserved');});
      return clone.innerHTML;
    };
    const same = label => expect(hash(withoutRequestedChanges(root)), label).toBe(hash(withoutRequestedChanges(reference.root)));
    same("实际游戏库");
    for (const [selector, label] of [
      ['[data-action="detail"][data-id="105600"]', "实际详情"],
      ['[data-action="profile"]', "实际画像展示"],
      ['[data-action="profile-tab"][data-tab="review"]', "实际审核展示"],
      ['[data-action="profile-tab"][data-tab="settings"]', "实际设置展示"],
      ['[data-action="import"]', "实际导入页"],
      ['[data-action="import-tab"][data-tab="manual"]', "实际手动表单"],
    ]) {
      reference.click(selector);
      fireEvent.click(root.querySelector(selector));
      same(label);
    }
    mounted.unmount();
    vi.restoreAllMocks();
  });
  it("保留原稿的全部 style 块并从应用入口引入", () => {
    const expected =
      [...html.matchAll(/<style>([\s\S]*?)<\/style>/g)]
        .map((match) => match[1])
        .join("\n") + "\n";
    expect(
      hash(
        readFileSync(resolve("src/reference.css"), "utf8").replace(
          /\r\n/g,
          "\n",
        ),
      ),
    ).toBe(hash(expected.replace(/\r\n/g, "\n")));
    expect(readFileSync(resolve("src/style.css"), "utf8").trim()).toMatch(
      /^@import "\.\/reference\.css";/,
    );
  });
  for (const width of [390, 720, 1280]) {
    it(`${width}px：游戏库、详情、画像各页、导入、推荐、攻略和登录 DOM 与原稿完全相同`, () => {
      vi.spyOn(Math, "random").mockReturnValue(0.25);
      const reference = original(width);
      const root = document.createElement("div");
      const view = createReferenceView(root);
      view.state.cols = Math.max(
        2,
        Math.min(7, Math.floor((width - (width < 720 ? 36 : 60) + 20) / 155)),
      );
      const same = (label) => {
        view.render();
        // Digest assertions avoid dumping the embedded cover image data.
        expect(hash(root.innerHTML), label).toBe(
          hash(reference.root.innerHTML),
        );
      };
      same("游戏库默认视图");
      reference.click('[data-action="more"]');
      view.state.expanded = true;
      same("完整游戏库");
      reference.click('[data-action="detail"][data-id="105600"]');
      view.state.page = "detail";
      same("游戏详情与记录");
      reference.click('[data-action="add-item"]');
      view.state.edit = { id: "new", target: "105600" };
      same("添加记录表单");
      reference.click('[data-action="profile"]');
      view.state.page = "profile";
      view.state.edit = null;
      same("整体画像");
      for (const tab of ["review", "settings", "history"]) {
        reference.click(`[data-action="profile-tab"][data-tab="${tab}"]`);
        view.state.profileTab = tab;
        same(tab);
      }
      reference.click('[data-action="profile-tab"][data-tab="settings"]');
      reference.click('[data-action="import"]');
      view.state.page = "import";
      same("Steam 导入");
      reference.click('[data-action="import-tab"][data-tab="manual"]');
      view.state.importTab = "manual";
      same("完整手动补录表单");
      reference.click('[data-action="library"]');
      view.state.page = "library";
      reference.click('[data-action="recommend"]');
      view.state.page = "recommend";
      same("推荐欢迎与条件区");
      reference.click('[data-action="chip"][data-value="自定义"]');
      view.current().conditions.time = "自定义";
      same("自定义时间");
      reference.click('[data-action="library"]');
      view.state.page = "library";
      reference.click('[data-action="detail"][data-id="105600"]');
      view.state.page = "detail";
      reference.click('[data-action="guide"]');
      const guide = view.newChat("guide", "105600");
      view.chats.push(guide);
      view.activeGuide = guide.id;
      view.state.page = "guide";
      same("攻略背景和帮助设置");
      reference.click('[data-action="logout"]');
      view.state.page = "login";
      same("登录");
      reference.click('[data-action="auth-tab"][data-tab="register"]');
      view.state.authTab = "register";
      same("注册");
      vi.restoreAllMocks();
    });
  }
});
