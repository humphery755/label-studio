import { render, screen } from "@testing-library/react";
import React from "react";
import { makePermissionChecker } from "@humansignal/core/providers/AuthProvider";
import * as authProviderModule from "@humansignal/core/providers/AuthProvider";
import { beforeEach, describe, expect, it, mock } from "bun:test";
import { hasOrgAdminPermission, useIsOrgAdmin } from "./hooks";

describe("hasOrgAdminPermission", () => {
  it("denies when permissions are undefined or empty", () => {
    expect(hasOrgAdminPermission(undefined)).toBe(false);
    expect(hasOrgAdminPermission(makePermissionChecker([]))).toBe(false);
  });

  it("allows when the permission list contains projects.change", () => {
    expect(hasOrgAdminPermission(makePermissionChecker(["projects.change"]))).toBe(true);
  });

  it("allows when the permission list contains the wildcard", () => {
    expect(hasOrgAdminPermission(makePermissionChecker(["*"]))).toBe(true);
  });

  it("denies when the permission list only negates projects.change", () => {
    expect(hasOrgAdminPermission(makePermissionChecker(["-projects.change"]))).toBe(false);
  });
});

describe("useIsOrgAdmin", () => {
  const Probe = () => React.createElement("span", { "data-testid": "is-admin" }, String(useIsOrgAdmin()));

  beforeEach(() => {
    mock.restore();
  });

  it("returns true when the user has projects.change", () => {
    spyOn(authProviderModule, "useAuth").mockReturnValue({
      permissions: makePermissionChecker(["projects.change"]),
    } as never);

    render(React.createElement(Probe));

    expect(screen.getByTestId("is-admin")).toHaveTextContent("true");
  });

  it("returns false when the user lacks the permission", () => {
    spyOn(authProviderModule, "useAuth").mockReturnValue({
      permissions: makePermissionChecker([]),
    } as never);

    render(React.createElement(Probe));

    expect(screen.getByTestId("is-admin")).toHaveTextContent("false");
  });
});
