import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { mock, spyOn } from "bun:test";
import { describe, expect, test } from "bun:test";
import * as core from "@humansignal/core";
import * as auth from "@humansignal/core/providers/AuthProvider";
import { makePermissionChecker } from "@humansignal/core/providers/AuthProvider";
import { MembershipActions } from "./MembershipActions";

// jsdom 未实现 scrollIntoView；Select 的选项点击路径会调用它
Element.prototype.scrollIntoView ??= () => {};

const ADMIN_AUTH = { permissions: makePermissionChecker(["projects.change"]) } as never;
const ANNOTATOR_AUTH = { permissions: makePermissionChecker(["annotations.create"]) } as never;

const pendingMember = {
  user: 7,
  email: "pending@example.com",
  role: "annotator",
  approved_at: null,
  deleted_at: null,
};

const approvedMember = {
  user: 8,
  email: "approved@example.com",
  role: "annotator",
  approved_at: "2026-12-24T00:00:00Z",
  deleted_at: null,
};

const renderWithQuery = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);

describe("MembershipActions", () => {
  test("pending member shows an approve button that calls iamMemberApprove", async () => {
    const invoke = mock(async () => ({}));
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue(ADMIN_AUTH);

    renderWithQuery(<MembershipActions organizationId={1} member={pendingMember} />);
    fireEvent.click(screen.getByRole("button", { name: "批准" }));
    expect(invoke).toHaveBeenCalledWith("iamMemberApprove", { pk: 1, userPk: 7 });
  });

  test("approved member shows role select and revoke; role change calls iamMemberRole with the body", async () => {
    const invoke = mock(async () => ({}));
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue(ADMIN_AUTH);

    renderWithQuery(<MembershipActions organizationId={1} member={approvedMember} />);
    fireEvent.click(screen.getByTestId(/select-trigger/));
    fireEvent.click(screen.getByTestId("select-option-admin"));
    expect(invoke).toHaveBeenCalledWith("iamMemberRole", { pk: 1, userPk: 8 }, { body: { role: "admin" } });

    fireEvent.click(screen.getByRole("button", { name: "撤销批准" }));
    expect(invoke).toHaveBeenCalledWith("iamMemberRevoke", { pk: 1, userPk: 8 });
  });

  test("remove button calls iamRemoveMember", async () => {
    const invoke = mock(async () => ({}));
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue(ADMIN_AUTH);

    renderWithQuery(<MembershipActions organizationId={1} member={approvedMember} />);
    fireEvent.click(screen.getByRole("button", { name: "移除" }));
    expect(invoke).toHaveBeenCalledWith("iamRemoveMember", { pk: 1, userPk: 8 });
  });

  test("renders nothing for non-admin users", () => {
    spyOn(core, "getApiInstance").mockReturnValue({ invoke: mock(async () => ({})) } as never);
    spyOn(auth, "useAuth").mockReturnValue(ANNOTATOR_AUTH);

    const { container } = renderWithQuery(<MembershipActions organizationId={1} member={approvedMember} />);
    expect(container.textContent).toBe("");
  });
});
