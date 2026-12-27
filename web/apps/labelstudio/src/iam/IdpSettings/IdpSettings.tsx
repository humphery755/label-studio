import { getApiInstance } from "@humansignal/core";
import { Button, Input, Select, Toggle, useToast } from "@humansignal/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useAuth } from "@humansignal/core/providers/AuthProvider";
import styles from "./IdpSettings.module.css";

type IdpConfig = {
  id: number;
  discovery_url: string;
  client_id: string;
  scopes: string;
  use_pkce: boolean;
  default_role: string;
  jit_enabled: boolean;
  has_secret: boolean;
  scim_enabled: boolean;
};

type ClaimMapping = {
  id: number;
  claim_name: string;
  claim_value: string;
  role: string | null;
  unit: number | null;
  unit_path: string | null;
};
type GroupMapping = {
  id: number;
  scim_group_display: string;
  external_id: string | null;
  project: number | null;
  unit: number | null;
  unit_path: string | null;
};
type OrgUnitRow = { id: number; name: string; path: string };

export const IdpSettingsPage = () => {
  const toast = useToast();
  const { user } = useAuth();
  const organizationId = user?.active_organization;
  const queryClient = useQueryClient();

  const idp = useQuery({
    queryKey: ["iam", "idp", organizationId],
    queryFn: () => getApiInstance().invoke("iamIdp", { pk: organizationId }) as Promise<IdpConfig | null>,
    enabled: organizationId != null,
  });

  const claims = useQuery({
    queryKey: ["iam", "idp-claims", organizationId],
    queryFn: () => getApiInstance().invoke("iamIdpClaims", { pk: organizationId }) as Promise<ClaimMapping[]>,
    enabled: organizationId != null,
  });

  const groups = useQuery({
    queryKey: ["iam", "idp-groups", organizationId],
    queryFn: () => getApiInstance().invoke("iamIdpGroups", { pk: organizationId }) as Promise<GroupMapping[]>,
    enabled: organizationId != null,
  });

  const units = useQuery({
    queryKey: ["iam", "units", organizationId],
    queryFn: () => getApiInstance().invoke("iamUnits", { pk: organizationId }) as Promise<OrgUnitRow[]>,
    enabled: organizationId != null,
  });

  const [form, setForm] = useState({
    discovery_url: "",
    client_id: "",
    client_secret: "",
    default_role: "annotator",
    jit_enabled: true,
  });

  useEffect(() => {
    if (idp.data) {
      setForm({
        discovery_url: idp.data.discovery_url,
        client_id: idp.data.client_id,
        client_secret: "",
        default_role: idp.data.default_role,
        jit_enabled: idp.data.jit_enabled,
      });
    }
  }, [idp.data]);

  const saveIdp = useMutation({
    mutationFn: () => getApiInstance().invoke("iamIdpSave", { pk: organizationId }, { body: form }),
    onSuccess: () => {
      toast.show({ message: "企业身份服务配置已保存", type: "success" });
      void queryClient.invalidateQueries({ queryKey: ["iam", "idp", organizationId] });
    },
    onError: () => toast.show({ message: "保存失败，请检查字段", type: "error" }),
  });

  const addClaim = useMutation({
    mutationFn: (body: { claim_name: string; claim_value: string; role?: string; unit?: number }) =>
      getApiInstance().invoke("iamIdpClaimAdd", { pk: organizationId }, { body }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["iam", "idp-claims", organizationId] }),
  });

  const addGroupMapping = useMutation({
    mutationFn: (body: { scim_group_display: string; project?: number; unit?: number }) =>
      getApiInstance().invoke("iamIdpGroupAdd", { pk: organizationId }, { body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["iam", "idp-groups", organizationId] });
      setGroupDraft({ scim_group_display: "", target_kind: "unit", target: "" });
    },
  });

  const removeRow = useMutation({
    mutationFn: ({ kind, rowId }: { kind: "claim" | "group"; rowId: number }) =>
      kind === "claim"
        ? getApiInstance().invoke("iamIdpClaimDelete", { pk: organizationId, rowId })
        : getApiInstance().invoke("iamIdpGroupDelete", { pk: organizationId, rowId }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["iam", "idp-claims", organizationId] });
      void queryClient.invalidateQueries({ queryKey: ["iam", "idp-groups", organizationId] });
    },
  });

  const [claimDraft, setClaimDraft] = useState({
    claim_name: "groups",
    claim_value: "",
    role: "admin",
    unit: "",
  });
  const [groupDraft, setGroupDraft] = useState<{ scim_group_display: string; target_kind: "unit" | "project"; target: string }>({
    scim_group_display: "",
    target_kind: "unit",
    target: "",
  });

  if (organizationId == null) return null;

  return (
    <div className={styles.page}>
      <h3>企业身份服务（OIDC）</h3>
      <p className={styles.hint}>配置本组织的企业 IdP 后，成员可用企业账号登录（首次登录自动建号）。</p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void saveIdp.mutate();
        }}
      >
        <Input
          label="Discovery 地址"
          placeholder="https://idp.example.com/.well-known/openid-configuration"
          value={form.discovery_url}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
            setForm((f) => ({ ...f, discovery_url: e.target.value }))
          }
        />
        <Input
          label="Client ID"
          placeholder="ls-client"
          value={form.client_id}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) => setForm((f) => ({ ...f, client_id: e.target.value }))}
        />
        <Input
          label={idp.data?.has_secret ? "Client Secret（留空保持不变）" : "Client Secret（PKCE public client 可留空）"}
          type="password"
          value={form.client_secret}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
            setForm((f) => ({ ...f, client_secret: e.target.value }))
          }
        />
        <Select
          label="默认角色"
          value={form.default_role}
          options={[
            { value: "annotator", label: "标注员" },
            { value: "admin", label: "管理员" },
          ]}
          onChange={(v: string) => setForm((f) => ({ ...f, default_role: v }))}
        />
        <Toggle
          label="开放自动注册（JIT）"
          checked={form.jit_enabled}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
            setForm((f) => ({ ...f, jit_enabled: e.target.checked }))
          }
        />
        <Button variant="primary" type="submit" disabled={saveIdp.isPending}>
          保存
        </Button>
      </form>

      <h3>角色映射</h3>
      <p className={styles.hint}>
        IdP claim 命中映射时授予角色或加入部门（两者至少填一）；未命中走默认角色。
      </p>
      <div className={styles.row}>
        <Input
          placeholder="claim 名（如 groups）"
          value={claimDraft.claim_name}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
            setClaimDraft((c) => ({ ...c, claim_name: e.target.value }))
          }
        />
        <Input
          placeholder="claim 值（如 ls-admins）"
          value={claimDraft.claim_value}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
            setClaimDraft((c) => ({ ...c, claim_value: e.target.value }))
          }
        />
        <Select
          label="角色（可选）"
          value={claimDraft.role}
          options={[
            { value: "none", label: "不映射角色" },
            { value: "admin", label: "管理员" },
            { value: "annotator", label: "标注员" },
          ]}
          onChange={(v: string) => setClaimDraft((c) => ({ ...c, role: v === "none" ? "" : v }))}
        />
        <Select
          label="部门（可选）"
          value={claimDraft.unit}
          options={[
            { value: "", label: "不映射部门" },
            ...(units.data ?? []).map((unit) => ({ value: String(unit.id), label: unit.path })),
          ]}
          onChange={(v: string) => setClaimDraft((c) => ({ ...c, unit: v }))}
        />
        <Button
          variant="primary"
          onClick={() => {
            if (claimDraft.claim_name && claimDraft.claim_value && (claimDraft.role || claimDraft.unit)) {
              addClaim.mutate({
                claim_name: claimDraft.claim_name,
                claim_value: claimDraft.claim_value,
                ...(claimDraft.role ? { role: claimDraft.role } : {}),
                ...(claimDraft.unit ? { unit: Number(claimDraft.unit) } : {}),
              });
              setClaimDraft({ claim_name: claimDraft.claim_name, claim_value: "", role: "admin", unit: "" });
            }
          }}
        >
          添加映射
        </Button>
      </div>
      {(claims.data ?? []).map((row) => (
        <div key={row.id} className={styles.listRow}>
          <span>
            {row.claim_name} = {row.claim_value} →{" "}
            {row.role === "admin" ? "管理员" : row.role === "annotator" ? "标注员" : ""}
            {row.unit_path ? ` 部门 ${row.unit_path}` : ""}
          </span>
          <Button variant="ghost" onClick={() => removeRow.mutate({ kind: "claim", rowId: row.id })}>
            移除
          </Button>
        </div>
      ))}

      <h3>SCIM 组映射</h3>
      <p className={styles.hint}>
        IdP 推送的 SCIM 组成员将自动加入目标（项目成员或部门成员，二选一）；需先在服务器生成 SCIM token。
      </p>
      <div className={styles.row}>
        <Input
          placeholder="SCIM 组名"
          value={groupDraft.scim_group_display}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
            setGroupDraft((g) => ({ ...g, scim_group_display: e.target.value }))
          }
        />
        <Select
          label="目标类型"
          value={groupDraft.target_kind}
          options={[
            { value: "unit", label: "部门" },
            { value: "project", label: "项目" },
          ]}
          onChange={(v: string) => setGroupDraft((g) => ({ ...g, target_kind: v as "unit" | "project", target: "" }))}
        />
        {groupDraft.target_kind === "unit" ? (
          <Select
            label="部门"
            value={groupDraft.target}
            options={(units.data ?? []).map((unit) => ({ value: String(unit.id), label: unit.path }))}
            onChange={(v: string) => setGroupDraft((g) => ({ ...g, target: v }))}
          />
        ) : (
          <Input
            placeholder="项目 id"
            value={groupDraft.target}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
              setGroupDraft((g) => ({ ...g, target: e.target.value }))
            }
          />
        )}
        <Button
          variant="primary"
          disabled={!groupDraft.scim_group_display.trim() || !groupDraft.target}
          onClick={() => {
            const display = groupDraft.scim_group_display.trim();
            if (!display || !groupDraft.target) return;
            addGroupMapping.mutate({
              scim_group_display: display,
              ...(groupDraft.target_kind === "unit"
                ? { unit: Number(groupDraft.target) }
                : { project: Number(groupDraft.target) }),
            });
          }}
        >
          添加组映射
        </Button>
      </div>
      {(groups.data ?? []).map((row) => (
        <div key={row.id} className={styles.listRow}>
          <span>
            组「{row.scim_group_display}」→{" "}
            {row.unit_path ? `部门 ${row.unit_path}` : row.project ? `项目 #${row.project}` : "未映射"}
          </span>
          <Button variant="ghost" onClick={() => removeRow.mutate({ kind: "group", rowId: row.id })}>
            移除
          </Button>
        </div>
      ))}
      {idp.data?.scim_enabled ? (
        <p className={styles.hint}>SCIM 供给已启用。</p>
      ) : (
        <p className={styles.hint}>SCIM 未启用：在服务器运行 iam_scim_token 命令生成令牌后生效。</p>
      )}
    </div>
  );
};

IdpSettingsPage.title = "SSO";
IdpSettingsPage.path = "/sso";
