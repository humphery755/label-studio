import { getApiInstance } from "@humansignal/core";
import { Button, Input, useToast } from "@humansignal/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useAuth } from "@humansignal/core/providers/AuthProvider";
import styles from "./OrgUnits.module.css";

export type OrgUnitRow = {
  id: number;
  name: string;
  path: string;
  parent: number | null;
  member_count: number;
  project_count: number;
};

type UnitMemberRow = { user: number; email: string; source: string };
type UserOption = { id: number; email: string };

const depthOf = (path: string) => path.split("/").filter(Boolean).length - 1;

export const OrgUnitsPage = () => {
  const toast = useToast();
  const { user } = useAuth();
  const organizationId = user?.active_organization;
  const queryClient = useQueryClient();
  const [newChildOf, setNewChildOf] = useState<number | null>(null);
  const [newName, setNewName] = useState("");
  const [expanded, setExpanded] = useState<number | null>(null);
  const [memberSearch, setMemberSearch] = useState("");

  const units = useQuery({
    queryKey: ["iam", "units", organizationId],
    queryFn: () => getApiInstance().invoke("iamUnits", { pk: organizationId }) as Promise<OrgUnitRow[]>,
    enabled: organizationId != null,
  });

  const unitMembers = useQuery({
    queryKey: ["iam", "unit-members", expanded],
    queryFn: () =>
      getApiInstance().invoke("iamUnitMembers", { pk: organizationId, unitId: expanded }) as Promise<
        UnitMemberRow[]
      >,
    enabled: expanded != null,
  });

  const users = useQuery({
    queryKey: ["iam", "users-search", memberSearch],
    queryFn: () => getApiInstance().invoke("users", { search: memberSearch }) as Promise<UserOption[]>,
    enabled: memberSearch.length > 0,
  });

  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ["iam", "units", organizationId] });
  const invalidateMembers = () =>
    void queryClient.invalidateQueries({ queryKey: ["iam", "unit-members", expanded] });

  const run = async (action: () => Promise<unknown>, after?: () => void) => {
    try {
      await action();
      after?.();
    } catch (error) {
      const detail = (error as { detail?: string })?.detail;
      toast.show({ message: detail || "操作失败，请重试", type: "error" });
    }
  };

  const createRoot = (name: string) =>
    run(
      () => getApiInstance().invoke("iamUnits", { pk: organizationId }, { body: { name } }),
      () => {
        setNewName("");
        invalidate();
      },
    );
  const createChild = (name: string, parent: number) =>
    run(
      () => getApiInstance().invoke("iamUnits", { pk: organizationId }, { body: { name, parent } }),
      () => {
        setNewName("");
        setNewChildOf(null);
        invalidate();
      },
    );
  const rename = (unitId: number, name: string) =>
    run(
      () => getApiInstance().invoke("iamUnitSave", { pk: organizationId, unitId }, { body: { name } }),
      invalidate,
    );
  const move = (unitId: number, parent: number | null) =>
    run(
      () => getApiInstance().invoke("iamUnitSave", { pk: organizationId, unitId }, { body: { parent } }),
      invalidate,
    );
  const remove = (unitId: number) =>
    run(() => getApiInstance().invoke("iamUnitDelete", { pk: organizationId, unitId }), invalidate);
  const linkProject = (unitId: number, project: number) =>
    run(
      () => getApiInstance().invoke("iamUnitProjects", { pk: organizationId, unitId }, { body: { project } }),
      invalidate,
    );
  const unlinkProject = (unitId: number, projectId: number) =>
    run(
      () => getApiInstance().invoke("iamUnitProjectDelete", { pk: organizationId, unitId, projectId }),
      invalidate,
    );
  const addMember = (unitId: number, userId: number) =>
    run(
      () => getApiInstance().invoke("iamUnitMembers", { pk: organizationId, unitId }, { body: { user_id: userId } }),
      () => {
        setMemberSearch("");
        invalidateMembers();
      },
    );
  const removeMember = (unitId: number, userId: number) =>
    run(
      () => getApiInstance().invoke("iamUnitMemberDelete", { pk: organizationId, unitId, userId }),
      () => {
        invalidateMembers();
        invalidate();
      },
    );

  const rows = units.data ?? [];

  if (organizationId == null) return null;

  return (
    <div className={styles.page}>
      <h3>组织结构</h3>
      <p className={styles.hint}>部门树：成员自动可见其部门及子部门所挂载的项目（继承）。</p>

      <div className={styles.row}>
        <Input
          placeholder="新部门名"
          value={newChildOf === null ? newName : ""}
          onChange={(event: React.ChangeEvent<HTMLInputElement>) => {
            if (newChildOf === null) setNewName(event.target.value);
          }}
        />
        <Button
          variant="primary"
          disabled={newChildOf !== null || !newName.trim()}
          onClick={() => newName.trim() && createRoot(newName.trim())}
        >
          新建部门
        </Button>
      </div>

      {rows.map((row) => (
        <div key={row.id} className={styles.listRow}>
          <div className={styles.treeRow} style={{ paddingLeft: `${depthOf(row.path) * 16 + 8}px` }}>
            <span className={styles.unitName}>{row.name}</span>
            <span className={styles.counts}>
              成员 {row.member_count} · 项目 {row.project_count}
            </span>
          </div>
          <div className={styles.actions}>
            <Button size="small" look="ghost" onClick={() => setNewChildOf(row.id)}>
              新建子部门
            </Button>
            <Button
              size="small"
              look="ghost"
              onClick={() => {
                const name = window.prompt("新部门名", row.name);
                if (name && name !== row.name) rename(row.id, name);
              }}
            >
              改名
            </Button>
            <Button
              size="small"
              look="ghost"
              onClick={() => {
                const target = window.prompt("移动到部门 id（留空 = 顶层）", "");
                move(row.id, target ? Number(target) : null);
              }}
            >
              移动
            </Button>
            <Button
              size="small"
              look="ghost"
              onClick={() => {
                const id = window.prompt("挂载项目 id", "");
                if (id) linkProject(row.id, Number(id));
              }}
            >
              挂载项目
            </Button>
            <Button
              size="small"
              look="ghost"
              onClick={() => {
                const id = window.prompt("卸载项目 id", "");
                if (id) unlinkProject(row.id, Number(id));
              }}
            >
              卸载
            </Button>
            <Button size="small" look="ghost" onClick={() => setExpanded(expanded === row.id ? null : row.id)}>
              {expanded === row.id ? "收起成员" : "成员"}
            </Button>
            <Button size="small" look="ghost" onClick={() => remove(row.id)}>
              删除
            </Button>
          </div>
        </div>
      ))}

      {newChildOf !== null && (
        <div className={styles.row}>
          <Input
            placeholder={`「${rows.find((r) => r.id === newChildOf)?.name ?? ""}」的子部门名`}
            value={newName}
            onChange={(event: React.ChangeEvent<HTMLInputElement>) => setNewName(event.target.value)}
          />
          <Button
            variant="primary"
            disabled={!newName.trim()}
            onClick={() => {
              if (newName.trim()) {
                createChild(newName.trim(), newChildOf);
              }
            }}
          >
            创建子部门
          </Button>
        </div>
      )}

      {expanded != null && (
        <div className={styles.membersPanel}>
          <h4>部门成员 · {rows.find((r) => r.id === expanded)?.name}</h4>
          <div className={styles.row}>
            <Input
              placeholder="搜索组织用户邮箱并添加"
              value={memberSearch}
              onChange={(event: React.ChangeEvent<HTMLInputElement>) => setMemberSearch(event.target.value)}
            />
            {memberSearch.length > 0 && (
              <ul className={styles.results}>
                {(users.data ?? []).map((option) => (
                  <li key={option.id}>
                    <Button size="small" look="ghost" onClick={() => addMember(expanded, option.id)}>
                      {option.email}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <ul className={styles.members}>
            {(unitMembers.data ?? []).map((member) => (
              <li key={member.user} className={styles.memberRow}>
                <span>{member.email}</span>
                <span className={styles.source}>{member.source}</span>
                <Button size="small" look="ghost" onClick={() => removeMember(expanded, member.user)}>
                  移除
                </Button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
};

OrgUnitsPage.title = "组织结构";
OrgUnitsPage.path = "/org-units";
