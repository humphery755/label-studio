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
      return {};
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
    expect(screen.getByText(/iam_scim_token/)).toBeTruthy();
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
});
