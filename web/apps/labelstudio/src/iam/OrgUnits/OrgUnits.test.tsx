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
      expect(invoke).toHaveBeenCalledWith(
        "iamUnits",
        { pk: 1 },
        { body: { name: "三科", parent: 1 } },
      ),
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
});
