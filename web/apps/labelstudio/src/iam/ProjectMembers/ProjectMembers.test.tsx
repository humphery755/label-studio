import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { mock, spyOn } from "bun:test";
import { describe, expect, test } from "bun:test";
import * as core from "@humansignal/core";
import { ProjectMembersPage } from "./ProjectMembers";

// jsdom 未实现 scrollIntoView
Element.prototype.scrollIntoView ??= () => {};

const membersFixture = [
  { id: 11, user: 7, email: "active@example.com", enabled: true, created_at: "2026-12-24T00:00:00Z" },
  { id: 12, user: 9, email: "disabled@example.com", enabled: false, created_at: "2026-12-24T00:00:00Z" },
];

const renderPage = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ProjectMembersPage projectId={5} />
    </QueryClientProvider>,
  );

describe("ProjectMembersPage", () => {
  test("renders the member list with emails and enabled state", async () => {
    const invoke = mock(async (name: string) => {
      if (name === "iamProjectMembers") return membersFixture;
      return [];
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);

    renderPage();
    expect(await screen.findByText("active@example.com")).toBeTruthy();
    expect(screen.getByText("disabled@example.com")).toBeTruthy();
    expect(screen.getByText("已禁用")).toBeTruthy();
  });

  test("searching users calls the users endpoint and adding one calls iamAddProjectMember", async () => {
    const invoke = mock(async (name: string) => {
      if (name === "iamProjectMembers") return membersFixture;
      if (name === "users") return [{ id: 42, email: "newbie@example.com" }];
      return {};
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);

    renderPage();
    fireEvent.change(screen.getByPlaceholderText("搜索组织用户"), { target: { value: "newbie" } });
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("users", { search: "newbie" }), { timeout: 2000 });
    fireEvent.click(await screen.findByText("newbie@example.com"));
    await waitFor(() =>
      expect(invoke).toHaveBeenCalledWith("iamAddProjectMember", { pk: 5 }, { body: { user_id: 42 } }),
    );
  });

  test("removing a member calls iamDeleteProjectMember with the member pk", async () => {
    const invoke = mock(async (name: string) => {
      if (name === "iamProjectMembers") return membersFixture;
      return {};
    });
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);

    renderPage();
    fireEvent.click(await screen.findByTestId("remove-member-11"));
    expect(invoke).toHaveBeenCalledWith("iamDeleteProjectMember", { pk: 5, memberPk: 11 });
  });

  test("empty member list renders the empty state", async () => {
    const invoke = mock(async () => []);
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);

    renderPage();
    expect(await screen.findByText("暂无成员")).toBeTruthy();
  });
});
