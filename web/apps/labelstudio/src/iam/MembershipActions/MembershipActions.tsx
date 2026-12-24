import { getApiInstance } from "@humansignal/core";
import { Button, Select, useToast } from "@humansignal/ui";
import { useQueryClient } from "@tanstack/react-query";
import { useIsOrgAdmin } from "../hooks";
import styles from "./MembershipActions.module.css";

export type IamMembership = {
  user: number;
  email: string;
  role: "admin" | "annotator";
  approved_at: string | null;
  deleted_at: string | null;
};

type MembershipActionsProps = {
  organizationId: number;
  member: IamMembership;
};

export const MembershipActions = ({ organizationId, member }: MembershipActionsProps) => {
  const isAdmin = useIsOrgAdmin();
  const toast = useToast();
  const queryClient = useQueryClient();

  if (!isAdmin) return null;

  const invalidateMembers = () => {
    void queryClient.invalidateQueries({ queryKey: ["iam", "org-members", organizationId] });
    void queryClient.invalidateQueries({ queryKey: ["organizations", organizationId, "memberships"] });
  };

  const run = async (action: () => Promise<unknown>) => {
    try {
      await action();
      invalidateMembers();
    } catch {
      toast.show({ message: "操作失败，请重试", type: "error" });
    }
  };

  const approve = () =>
    run(() => getApiInstance().invoke("iamMemberApprove", { pk: organizationId, userPk: member.user }));
  const revoke = () =>
    run(() => getApiInstance().invoke("iamMemberRevoke", { pk: organizationId, userPk: member.user }));
  const changeRole = (role: "admin" | "annotator") =>
    run(() =>
      getApiInstance().invoke("iamMemberRole", { pk: organizationId, userPk: member.user }, { body: { role } }),
    );
  const remove = () =>
    run(() => getApiInstance().invoke("iamRemoveMember", { pk: organizationId, userPk: member.user }));

  return (
    <div className={styles.actions}>
      {member.approved_at === null ? (
        <Button size="small" variant="primary" onClick={approve}>
          批准
        </Button>
      ) : (
        <>
          <Select
            value={member.role}
            options={[
              { value: "admin", label: "管理员" },
              { value: "annotator", label: "标注员" },
            ]}
            onChange={(value) => changeRole(value as "admin" | "annotator")}
          />
          <Button size="small" look="ghost" onClick={revoke}>
            撤销批准
          </Button>
        </>
      )}
      <Button size="small" look="ghost" onClick={remove}>
        移除
      </Button>
    </div>
  );
};
