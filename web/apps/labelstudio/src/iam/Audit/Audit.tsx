import { getApiInstance } from "@humansignal/core";
import { Button, Input, Select } from "@humansignal/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useAuth } from "@humansignal/core/providers/AuthProvider";
import styles from "./Audit.module.css";

type AuditRow = {
  id: number;
  user: number | null;
  email: string | null;
  source: string;
  event: string;
  rule: string;
  detail: Record<string, unknown>;
  created_at: string;
};

type AccessExplain = {
  user: number;
  is_admin: boolean;
  projects: {
    project: number;
    direct: boolean;
    units: { member_path: string; linked_path: string; inherited: boolean; source: string }[];
  }[];
};

const PAGE_SIZE = 50;

export const AuditPage = () => {
  const { user } = useAuth();
  const organizationId = user?.active_organization;
  const [source, setSource] = useState<string>("");
  const [offset, setOffset] = useState(0);
  const [explainUser, setExplainUser] = useState("");

  const audit = useQuery({
    queryKey: ["iam", "audit", organizationId, source, offset],
    queryFn: () =>
      getApiInstance().invoke("iamAudit", {
        pk: organizationId,
        ...(source ? { source } : {}),
        limit: PAGE_SIZE,
        offset,
      }) as Promise<{ total: number; results: AuditRow[] }>,
    enabled: organizationId != null,
  });

  const explainInputInvalid = explainUser.length > 0 && !/^\d+$/.test(explainUser.trim());
  const explain = useQuery({
    queryKey: ["iam", "access-explain", organizationId, explainUser],
    queryFn: () =>
      getApiInstance().invoke("iamAccess", { pk: organizationId, user: Number(explainUser) }) as Promise<AccessExplain>,
    enabled: organizationId != null && explainUser.length > 0 && !explainInputInvalid,
  });

  if (organizationId == null) return null;

  const rows = audit.data?.results ?? [];
  const total = audit.data?.total ?? 0;

  return (
    <div className={styles.page}>
      <h3>访问审计</h3>
      <p className={styles.hint}>供给与管理变更的历史记录（只增不改）；「访问分解」现算某用户当前的项目访问来源。</p>

      <div className={styles.filters}>
        <Select
          label="来源"
          value={source}
          options={[
            { value: "", label: "全部来源" },
            { value: "oidc", label: "OIDC" },
            { value: "scim", label: "SCIM" },
            { value: "manual", label: "手工" },
          ]}
          onChange={(value: string) => {
            setSource(value);
            setOffset(0);
          }}
        />
      </div>

      <table className={styles.table}>
        <thead>
          <tr>
            <th>时间</th>
            <th>用户</th>
            <th>来源</th>
            <th>事件</th>
            <th>规则</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <td>{new Date(row.created_at).toLocaleString()}</td>
              <td>{row.email ?? "—"}</td>
              <td>{row.source}</td>
              <td>{row.event}</td>
              <td>{row.rule || "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className={styles.pager}>
        <Button
          size="small"
          look="ghost"
          disabled={offset === 0}
          onClick={() => setOffset(Math.max(offset - PAGE_SIZE, 0))}
        >
          上一页
        </Button>
        <span className={styles.hint}>
          {total === 0 ? "暂无记录" : `${offset + 1}-${Math.min(offset + PAGE_SIZE, total)} / ${total}`}
        </span>
        <Button
          size="small"
          look="ghost"
          disabled={offset + PAGE_SIZE >= total}
          onClick={() => setOffset(offset + PAGE_SIZE)}
        >
          下一页
        </Button>
      </div>

      <h3>访问分解</h3>
      <div className={styles.explainInput}>
        <Input
          placeholder="输入用户 id 查询其项目访问来源"
          value={explainUser}
          onChange={(event: React.ChangeEvent<HTMLInputElement>) => setExplainUser(event.target.value)}
        />
        {explainInputInvalid && <p className={styles.hint}>请输入数字用户 id</p>}
      </div>

      {explain.data && (
        <div className={styles.explainPanel}>
          {explain.data.is_admin && <p className={styles.hint}>该用户是组织管理员：可见全部组织项目。</p>}
          {explain.data.projects.map((row) => (
            <div key={row.project} className={styles.explainRow}>
              <span className={styles.projectId}>项目 #{row.project}</span>
              {row.direct && <span className={styles.badge}>直接成员</span>}
              {row.units.map((unit) => (
                <span key={`${unit.member_path}-${unit.linked_path}`} className={styles.badge}>
                  {unit.inherited ? `继承自 ${unit.member_path}` : `本部门 ${unit.member_path}`}
                  {unit.inherited && `（挂载于 ${unit.linked_path}）`}
                </span>
              ))}
              {!row.direct && row.units.length === 0 && <span className={styles.hint}>无部门来源</span>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

AuditPage.title = "访问审计";
AuditPage.path = "/audit";
