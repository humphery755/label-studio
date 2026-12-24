import { getApiInstance } from "@humansignal/core";
import { useAuth } from "@humansignal/core/providers/AuthProvider";
import type { AuthPermissions } from "@humansignal/core/providers/AuthProvider";
import { useMutation } from "@tanstack/react-query";
import { atomWithQuery } from "jotai-tanstack-query";

export const ORG_ADMIN_PERMISSION = "projects.change";

export type IamOrganization = {
  id: number;
  title: string;
};

export const hasOrgAdminPermission = (permissions?: AuthPermissions): boolean => {
  if (!permissions) return false;
  return permissions.can(ORG_ADMIN_PERMISSION);
};

export const useIsOrgAdmin = (): boolean => hasOrgAdminPermission(useAuth().permissions);

export const iamOrganizationsAtom = atomWithQuery(() => ({
  queryKey: ["iam", "organizations"],
  async queryFn() {
    const api = getApiInstance();
    return await api.invoke<IamOrganization[]>("iamOrganizations");
  },
}));

export const useSwitchOrganization = () =>
  useMutation({
    mutationFn: async ({ pk }: { pk: number }) => {
      const api = getApiInstance();
      return await api.invoke("iamSwitchOrganization", { pk });
    },
    onSuccess() {
      window.location.assign("/projects");
    },
  });
