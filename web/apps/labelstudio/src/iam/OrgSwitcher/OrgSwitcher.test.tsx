import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { mock, spyOn } from "bun:test";
import { describe, expect, test } from "bun:test";
import * as core from "@humansignal/core";
import * as auth from "@humansignal/core/providers/AuthProvider";
import { OrgSwitcher } from "./OrgSwitcher";
import { useSwitchOrganization } from "../hooks";

// jsdom 未实现 scrollIntoView；Select 的选项点击路径会调用它
Element.prototype.scrollIntoView ??= () => {};

describe("useSwitchOrganization (pins the { pk } contract of C1)", () => {
  test("mutateAsync({ pk: id }) calls iamSwitchOrganization with { pk: id }", async () => {
    const invoke = mock(async () => ({}));
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    const Probe = () => {
      const mutation = useSwitchOrganization();
      return <button onClick={() => void mutation.mutateAsync({ pk: 2 })}>switch</button>;
    };

    render(
      <QueryClientProvider client={new QueryClient()}>
        <Probe />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByText("switch"));
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("iamSwitchOrganization", { pk: 2 }));
  });
});

describe("OrgSwitcher", () => {
  const orgs = [
    { id: 1, title: "Team A" },
    { id: 2, title: "Team B" },
  ];

  test("clicking another organization calls onSwitch once with that id", () => {
    const onSwitch = mock((_id: number) => Promise.resolve());
    render(<OrgSwitcher organizations={orgs} currentId={1} onSwitch={onSwitch} isSwitching={false} />);
    fireEvent.click(screen.getByTestId(/select-trigger/));
    fireEvent.click(screen.getByTestId("select-option-2"));
    expect(onSwitch).toHaveBeenCalledTimes(1);
    expect(onSwitch).toHaveBeenCalledWith(2);
  });

  test("current organization is the selected value", () => {
    const onSwitch = mock((_id: number) => Promise.resolve());
    const { container } = render(
      <OrgSwitcher organizations={orgs} currentId={2} onSwitch={onSwitch} isSwitching={false} />,
    );
    const native = container.querySelector("select");
    expect(native).not.toBeNull();
    expect((native as HTMLSelectElement).value).toBe("2");
  });

  test("renders nothing when there is one or zero organizations", () => {
    const onSwitch = mock((_id: number) => Promise.resolve());
    const { container } = render(
      <OrgSwitcher organizations={[orgs[0]]} currentId={1} onSwitch={onSwitch} isSwitching={false} />,
    );
    expect(container.querySelector("select")).toBeNull();
  });
});
