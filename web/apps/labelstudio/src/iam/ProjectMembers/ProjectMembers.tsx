import { getApiInstance } from "@humansignal/core";
import { debounce } from "@humansignal/core/lib/utils/debounce";
import { IconPeople } from "@humansignal/icons";
import { Button, EmptyState, Input, useToast } from "@humansignal/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import styles from "./ProjectMembers.module.css";

type ProjectMemberRow = {
  id: number;
  user: number;
  email: string;
  enabled: boolean;
  created_at: string;
};

type UserOption = { id: number; email: string };

export const ProjectMembersPage = ({ projectId }: { projectId: number }) => {
  const toast = useToast();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");

  const debouncedSetSearch = useMemo(() => debounce(setSearch, 300), []);

  const members = useQuery({
    queryKey: ["iam", "project-members", projectId],
    queryFn: () => getApiInstance().invoke("iamProjectMembers", { pk: projectId }) as Promise<ProjectMemberRow[]>,
  });

  const users = useQuery({
    queryKey: ["iam", "users-search", search],
    queryFn: () => getApiInstance().invoke("users", { search }) as Promise<UserOption[]>,
    enabled: search.length > 0,
  });

  const invalidateMembers = () => {
    void queryClient.invalidateQueries({ queryKey: ["iam", "project-members", projectId] });
  };

  const run = async (action: () => Promise<unknown>, after?: () => void) => {
    try {
      await action();
      after?.();
    } catch {
      toast.show({ message: "操作失败，请重试", type: "error" });
    }
  };

  const addMember = (userId: number) =>
    run(
      () => getApiInstance().invoke("iamAddProjectMember", { pk: projectId }, { body: { user_id: userId } }),
      () => {
        invalidateMembers();
        setSearch("");
      },
    );

  const removeMember = (memberPk: number) =>
    run(() => getApiInstance().invoke("iamDeleteProjectMember", { pk: projectId, memberPk }), invalidateMembers);

  const rows = members.data ?? [];

  return (
    <div className={styles.page}>
      <div className={styles.search}>
        <Input placeholder="搜索组织用户" value={search} onChange={(event) => debouncedSetSearch(event.target.value)} />
        {search.length > 0 && (
          <ul className={styles.results}>
            {(users.data ?? []).map((user) => (
              <li key={user.id}>
                <Button size="small" look="ghost" onClick={() => addMember(user.id)}>
                  {user.email}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {rows.length === 0 ? (
        <EmptyState icon={<IconPeople />} title="暂无成员" description="从上方搜索组织用户并添加为项目成员" />
      ) : (
        <ul className={styles.members}>
          {rows.map((member) => (
            <li key={member.id} className={styles.memberRow}>
              <span>{member.email}</span>
              <span>{member.enabled ? "" : "已禁用"}</span>
              <Button
                size="small"
                look="ghost"
                data-testid={`remove-member-${member.id}`}
                onClick={() => removeMember(member.id)}
              >
                移除
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

ProjectMembersPage.title = "Members";
ProjectMembersPage.path = "/members";
