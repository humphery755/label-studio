import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, mock, spyOn } from "bun:test";
import { describe, expect, test } from "bun:test";
import * as core from "@humansignal/core";
import * as auth from "@humansignal/core/providers/AuthProvider";
import { OrgSwitcher, OrgSwitcherContainer } from "./OrgSwitcher";
import { useSwitchOrganization } from "../hooks";

// jsdom 未实现 scrollIntoView；Select 的选项点击路径会调用它
Element.prototype.scrollIntoView ??= () => {};

// spyOn 残留会让后续用例拿到上一个用例的 mock，逐用例还原
beforeEach(() => {
  mock.restore();
});

const orgs = [
  { id: 1, title: "Team A" },
  { id: 2, title: "Team B" },
];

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

describe("OrgSwitcherContainer", () => {
  // atomWithQuery 经 useAtomValue 返回 UseQueryResult 形状（数据在 .data），
  // Container 必须解开再传给展示组件，否则页面运行时 organizations.map is not a function
  test("renders the switcher when the query returns multiple organizations", async () => {
    const invoke = mock(async () => orgs);
    spyOn(core, "getApiInstance").mockReturnValue({ invoke } as never);
    spyOn(auth, "useAuth").mockReturnValue({ user: { active_organization: 1 } } as never);

    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <OrgSwitcherContainer />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(invoke).toHaveBeenCalled());
    // Radix Select 渲染为 trigger 按钮（data-value 为当前组织 id）；React flush 需再等一拍
    await waitFor(() => {
      const trigger = container.querySelector('[data-testid^="select-trigger"]');
      expect(trigger).not.toBeNull();
      expect(trigger?.getAttribute("data-value")).toBe("1");
    });
  });
});
