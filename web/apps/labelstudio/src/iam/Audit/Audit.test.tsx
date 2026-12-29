import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { mock, spyOn } from "bun:test";
import { describe, expect, test } from "bun:test";
import * as core from "@humansignal/core";
import * as auth from "@humansignal/core/providers/AuthProvider";
import { AuditPage } from "./Audit";

Element.prototype.scrollIntoView ??= () => {};

const AUDIT = {
  total: 2,
  results: [
    {
      id: 1,
      user: 5,
      email: "a@example.com",
      source: "scim",
      event: "scim_group_member_add",
      rule: "dept(#2) → unit#1",
      detail: {},
      created_at: "2026-12-27T10:00:00Z",
    },
    {
      id: 2,
      user: 6,
      email: "b@example.com",
      source: "oidc",
      event: "login_provision",
      rule: "email=b@example.com",
      detail: { joined_units: ["/交付部"] },
      created_at: "2026-12-27T11:00:00Z",
    },
  ],
};

const EXPLAIN = {
  user: 9,
  is_admin: false,
  projects: [
    {
      project: 3,
      direct: true,
      units: [],
    },
    {
      project: 4,
      direct: false,
      units: [{ member_path: "/交付部", linked_path: "/交付部/一科", inherited: true, source: "manual" }],
    },
  ],
};

describe("AuditPage", () => {
  test("renders audit rows with rule text", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamAudit") return AUDIT;
      return {};
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <AuditPage />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("iamAudit", { pk: 1, limit: 50, offset: 0 }));
    // 等待查询 resolve 后断言 DOM 内容（rule 含 → 特殊字符，函数 matcher 免受文本节点拆分影响）
    await waitFor(
      () => {
        expect(document.body.textContent).toContain("a@example.com");
        expect(document.body.textContent).toContain("login_provision");
        expect(document.body.textContent).toContain("email=b@example.com");
      },
      { timeout: 3000 },
    );
  });

  test("explain panel renders inherited source after entering user id", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamAudit") return { total: 0, results: [] };
      if (method === "iamAccess") return EXPLAIN;
      return {};
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <AuditPage />
      </QueryClientProvider>,
    );
    const input = screen.getByPlaceholderText("输入用户 id 查询其项目访问来源");
    fireEvent.change(input, { target: { value: "9" } });

    await waitFor(
      () => {
        expect(document.body.textContent).toContain("继承自 /交付部");
        expect(document.body.textContent).toContain("挂载于 /交付部/一科");
        expect(document.body.textContent).toContain("直接成员");
      },
      { timeout: 3000 },
    );
  });
});

describe("AuditPage input validation", () => {
  test("non-numeric user input shows validation hint instead of silent query", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamAudit") return { total: 0, results: [] };
      return {};
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <AuditPage />
      </QueryClientProvider>,
    );
    const input = screen.getByPlaceholderText("输入用户 id 查询其项目访问来源");
    fireEvent.change(input, { target: { value: "abc" } });

    await waitFor(
      () => {
        expect(document.body.textContent).toContain("请输入数字用户 id");
      },
      { timeout: 3000 },
    );
    // 不发起 iamAccess 请求（非数字不查询）
    const accessCall = invoke.mock.calls.find((args) => (args[0] as string) === "iamAccess");
    expect(accessCall).toBeUndefined();
  });
});
