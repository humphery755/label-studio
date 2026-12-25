import { useAuth } from "@humansignal/core/providers/AuthProvider";
import { Select, useToast } from "@humansignal/ui";
import { useAtomValue } from "jotai";
import { iamOrganizationsAtom, type IamOrganization, useSwitchOrganization } from "../hooks";
import styles from "./OrgSwitcher.module.css";

type OrgSwitcherProps = {
  organizations: IamOrganization[];
  currentId: number | null;
  onSwitch: (id: number) => Promise<unknown>;
  isSwitching: boolean;
};

export const OrgSwitcher = ({ organizations, currentId, onSwitch, isSwitching }: OrgSwitcherProps) => {
  if (organizations.length <= 1) return null;

  return (
    <div className={styles.switcher}>
      <Select
        value={currentId ?? undefined}
        options={organizations.map((org) => ({ value: org.id, label: org.title }))}
        onChange={(value) => void onSwitch(Number(value))}
        disabled={isSwitching}
      />
    </div>
  );
};

export const OrgSwitcherContainer = () => {
  const { user } = useAuth();
  const toast = useToast();
  // atomWithQuery 经 useAtomValue 返回 UseQueryResult（数据在 .data），必须解开再传给展示组件
  const organizations = useAtomValue(iamOrganizationsAtom).data;
  const switchOrganization = useSwitchOrganization();

  const handleSwitch = async (id: number) => {
    try {
      await switchOrganization.mutateAsync({ pk: id });
    } catch {
      toast.show({ message: "组织切换失败，请重试", type: "error" });
    }
  };

  return (
    <OrgSwitcher
      organizations={organizations ?? []}
      currentId={user?.active_organization ?? null}
      isSwitching={switchOrganization.isPending}
      onSwitch={handleSwitch}
    />
  );
};
