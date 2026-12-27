import { SidebarMenu } from "../../components/SidebarMenu/SidebarMenu";
import { WebhookPage } from "../WebhookPage/WebhookPage";
import { DangerZone } from "./DangerZone";
import { GeneralSettings } from "./GeneralSettings";
import { AnnotationSettings } from "./AnnotationSettings";
import { LabelingSettings } from "./LabelingSettings";
import { MachineLearningSettings } from "./MachineLearningSettings/MachineLearningSettings";
import { PredictionsSettings } from "./PredictionsSettings/PredictionsSettings";
import { StorageSettings } from "./StorageSettings/StorageSettings";
// [iam] 定制点：项目成员管理 tab（仅组织管理员可见）与管理员判定
import { ProjectMembersPage } from "../../iam/ProjectMembers/ProjectMembers";
import { IdpSettingsPage } from "../../iam/IdpSettings/IdpSettings";
// [iam] 定制点：部门层级与访问审计设置页
import { OrgUnitsPage } from "../../iam/OrgUnits/OrgUnits";
import { AuditPage } from "../../iam/Audit/Audit";
import { useIsOrgAdmin } from "../../iam/hooks";
import "./settings.prefix.css";

export const MenuLayout = ({ children, ...routeProps }) => {
  // [iam] 定制点：管理类 tab 仅组织管理员可见
  const isAdmin = useIsOrgAdmin();

  return (
    <SidebarMenu
      menuItems={[
        GeneralSettings,
        LabelingSettings,
        AnnotationSettings,
        isAdmin && MachineLearningSettings,
        isAdmin && PredictionsSettings,
        isAdmin && StorageSettings,
        isAdmin && WebhookPage,
        isAdmin && DangerZone,
        isAdmin && ProjectMembersPage,
        isAdmin && IdpSettingsPage,
        isAdmin && OrgUnitsPage,
        isAdmin && AuditPage,
      ].filter(Boolean)}
      path={routeProps.match.url}
      children={children}
    />
  );
};

const pages = {
  AnnotationSettings,
  LabelingSettings,
  MachineLearningSettings,
  PredictionsSettings,
  StorageSettings,
  WebhookPage,
  DangerZone,
  // [iam] 定制点：项目成员管理页、组织 SSO 配置页、组织结构与访问审计页
  ProjectMembersPage,
  IdpSettingsPage,
  OrgUnitsPage,
  AuditPage,
};

export const SettingsPage = {
  title: "Settings",
  path: "/settings",
  exact: true,
  layout: MenuLayout,
  component: GeneralSettings,
  pages,
};
