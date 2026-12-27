import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { mock, spyOn } from "bun:test";
import { describe, expect, test } from "bun:test";
import * as core from "@humansignal/core";
import * as auth from "@humansignal/core/providers/AuthProvider";
import { IdpSettingsPage } from "./IdpSettings";

Element.prototype.scrollIntoView ??= () => {};

const IDP_CONFIG = {
  id: 1,
  discovery_url: "https://idp.example.com/.well-known/x",
  client_id: "ls",
  scopes: "openid profile email",
  use_pkce: true,
  default_role: "annotator",
  jit_enabled: true,
  has_secret: true,
  scim_enabled: false,
};

describe("IdpSettingsPage", () => {
  test("loads config and renders form, claims and group mappings", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamIdp") return IDP_CONFIG;
      if (method === "iamIdpClaims") return [{ id: 3, claim_name: "groups", claim_value: "ls-admins", role: "admin" }];
      if (method === "iamIdpGroups") return [{ id: 5, scim_group_display: "team-a", project: 7 }];
      return [];
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <IdpSettingsPage />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("iamIdp", { pk: 1 }));
    expect(await screen.findByDisplayValue("https://idp.example.com/.well-known/x")).toBeTruthy();
    expect(screen.getByText(/ls-admins/)).toBeTruthy();
    expect(screen.getByText(/team-a/)).toBeTruthy();
    expect(screen.getAllByText(/iam_scim_token/).length).toBeGreaterThan(0);
  });

  test("save button invokes iamIdpSave with the form body", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamIdp") return null;
      return [];
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <IdpSettingsPage />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(invoke).toHaveBeenCalled());
    fireEvent.click(screen.getByText("保存"));
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("iamIdpSave", { pk: 1 }, { body: expect.anything() }));
  });

  test("renders nothing without organization", () => {
    spyOn(core, "getApiInstance").mockReturnValue({ invoke: mock(async () => ({})) } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: {} } as never);
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <IdpSettingsPage />
      </QueryClientProvider>,
    );
    expect(container.textContent).toBe("");
  });

  test("claim rows show unit target and claim add form offers unit select", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamIdp") return IDP_CONFIG;
      if (method === "iamUnits")
        return [{ id: 2, name: "交付部", path: "/交付部", parent: null, member_count: 0, project_count: 0 }];
      if (method === "iamIdpClaims")
        return [
          {
            id: 3,
            claim_name: "groups",
            claim_value: "dept-a",
            role: null,
            unit: 2,
            unit_path: "/交付部",
          },
        ];
      if (method === "iamIdpGroups") return [];
      return {};
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <IdpSettingsPage />
      </QueryClientProvider>,
    );
    await waitFor(
      () => {
        expect(document.body.textContent).toContain("部门 /交付部");
      },
      { timeout: 3000 },
    );
    expect(document.body.textContent).toContain("不映射部门");
  });

    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <IdpSettingsPage />
      </QueryClientProvider>,
    );
  test("group mapping add form renders target selectors and unit rows", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamIdp") return IDP_CONFIG;
      if (method === "iamUnits")
        return [{ id: 4, name: "研发部", path: "/研发部", parent: null, member_count: 0, project_count: 0 }];
      if (method === "iamIdpClaims") return [];
      if (method === "iamIdpGroups")
        return [
          { id: 9, scim_group_display: "grp-unit", external_id: null, project: null, unit: 4, unit_path: "/研发部" },
        ];
      return [];
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <IdpSettingsPage />
      </QueryClientProvider>,
    );
    await waitFor(
      () => {
        // 组映射行显示部门目标（SCIM 组名输入与目标类型 Select 同区渲染）
        expect(document.body.textContent).toContain("组「grp-unit」→ 部门 /研发部");
      },
      { timeout: 3000 },
    );
    expect(screen.getByPlaceholderText("SCIM 组名")).toBeTruthy();
    // 目标类型/部门 Select 是 Radix 封装（原生 select 不随 trigger 渲染，DOM 测试不可交互）；
    // 提交语义（project/unit 恰一校验等）由后端 test_idp_unit_api.py 覆盖
  });
});
