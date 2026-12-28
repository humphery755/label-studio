import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { mock, spyOn } from "bun:test";
import { describe, expect, test } from "bun:test";
import * as core from "@humansignal/core";
import * as auth from "@humansignal/core/providers/AuthProvider";
import { OrgUnitsPage } from "./OrgUnits";

Element.prototype.scrollIntoView ??= () => {};

const UNITS = [
  { id: 1, name: "交付部", path: "/交付部", parent: null, member_count: 2, project_count: 0 },
  { id: 2, name: "一科", path: "/交付部/一科", parent: 1, member_count: 0, project_count: 1 },
  { id: 3, name: "二科", path: "/交付部/二科", parent: 1, member_count: 0, project_count: 0 },
];

describe("OrgUnitsPage", () => {
  test("renders unit tree ordered by path with counts", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamUnits") return UNITS;
      return [];
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <OrgUnitsPage />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("iamUnits", { pk: 1 }));
    expect(await screen.findByText("交付部")).toBeTruthy();
    expect(screen.getByText("一科")).toBeTruthy();
    expect(screen.getByText("二科")).toBeTruthy();
    expect(screen.getByText(/成员 2/)).toBeTruthy();
  });

  test("creating a child unit invokes iamUnits with parent", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamUnits") return UNITS;
      return [];
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <OrgUnitsPage />
      </QueryClientProvider>,
    );
    await screen.findByText("交付部");

    fireEvent.click(screen.getAllByText("新建子部门")[0]);
    const input = await screen.findByPlaceholderText("「交付部」的子部门名");
    fireEvent.change(input, { target: { value: "三科" } });
    fireEvent.click(screen.getByText("创建子部门"));

    await waitFor(() =>
      expect(invoke).toHaveBeenCalledWith("iamUnits", { pk: 1 }, { body: { name: "三科", parent: 1 } }),
    );
  });

  test("delete invokes iamUnitDelete", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamUnits") return UNITS;
      return [];
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <OrgUnitsPage />
      </QueryClientProvider>,
    );
    await screen.findByText("交付部");
    fireEvent.click(screen.getAllByText("删除")[2]);
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("iamUnitDelete", { pk: 1, unitId: 3 }));
  });

  test("expanded panel lists linked projects and renders move options", async () => {
    const invoke = mock(async (method: string) => {
      if (method === "iamUnits") return UNITS;
      if (method === "iamUnitProjects") return [{ id: 11, project: 42 }];
      if (method === "projects") return { results: [{ id: 42, title: "uma-e2e" }] };
      return [];
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <OrgUnitsPage />
      </QueryClientProvider>,
    );
    await screen.findByText("交付部");

    // 展开一科详情：面板列出已挂项目（评审 I2——管理员须能看见挂载关系）
    fireEvent.click(screen.getAllByText("详情")[1]);
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("iamUnitProjects", { pk: 1, unitId: 2 }));
    expect(await screen.findByText(/项目 #42/)).toBeTruthy();

    // 移动改 Select 驱动（评审 I2——弃数字 prompt）：Radix 选项在 portal 渲染，
    // 断言落三个可验证面：不再出现旧 prompt 文案 + 挂载区存在 + projects 数据链路被取数
    expect(document.body.textContent).not.toContain("移动到部门 id");
    expect(document.body.textContent).not.toContain("挂载项目 id");
    expect(document.body.textContent).toContain("挂载项目");
    expect(invoke).toHaveBeenCalledWith("projects", {});
  });
});
