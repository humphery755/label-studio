import { Button, ModalWindow } from "@humansignal/ui";
import { useCallback, useMemo, useState } from "react";
import { getApiInstance, useUpdatePageTitle } from "@humansignal/core";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "@humansignal/core/providers/AuthProvider";
// [iam] 定制点：组织管理员判定（门控成员管理数据查询）
import { useIsOrgAdmin } from "../../../iam/hooks";
import { HeidiTips } from "../../../components/HeidiTips/HeidiTips";
import { Space } from "../../../components/Space/Space";
import { cn } from "../../../utils/bem";
import { FF_AUTH_TOKENS, FF_LSDV_E_297, isFF } from "../../../utils/feature-flags";
import "./PeopleInvitation.prefix.css";
import { PeopleList } from "./PeopleList";
import "./PeoplePage.prefix.css";
import { TokenSettingsModal } from "@humansignal/app-common/blocks/TokenSettingsModal";
import { IconPlus } from "@humansignal/icons";
import { InviteLink } from "./InviteLink";
import { SelectedUser } from "./SelectedUser";

export const PeoplePage = () => {
  const [tokenSettingsOpen, setTokenSettingsOpen] = useState(false);
  const [selectedUser, setSelectedUser] = useState(null);
  const [invitationOpen, setInvitationOpen] = useState(false);

  useUpdatePageTitle("People");

  // [iam] 定制点：拉取 iam 成员管理数据（仅组织管理员），供 SelectedUser 的操作面板使用
  const { user: currentUser } = useAuth();
  const isOrgAdmin = useIsOrgAdmin();
  const organizationId = currentUser?.active_organization;
  const { data: iamMembers } = useQuery({
    queryKey: ["iam", "org-members", organizationId],
    queryFn: () => getApiInstance().invoke("iamOrgMembers", { pk: organizationId }),
    enabled: isOrgAdmin && organizationId != null,
  });
  const selectedMember = useMemo(
    () => (iamMembers ?? []).find((m) => m.user === selectedUser?.user),
    [iamMembers, selectedUser],
  );

  const selectUser = useCallback(
    (user) => {
      setSelectedUser(user);

      localStorage.setItem("selectedUser", user?.id);
    },
    [setSelectedUser],
  );

  const showApiTokenSettingsModal = useCallback(() => {
    setTokenSettingsOpen(true);
    __lsa("organization.token_settings");
  }, []);

  const defaultSelected = useMemo(() => {
    return localStorage.getItem("selectedUser");
  }, []);

  return (
    <div className={cn("people").toClassName()}>
      <div className={cn("people").elem("controls").toClassName()}>
        <Space spread>
          <Space />

          <Space>
            {isFF(FF_AUTH_TOKENS) && (
              <Button look="outlined" onClick={showApiTokenSettingsModal} aria-label="Show API token settings">
                API Tokens Settings
              </Button>
            )}
            <Button
              leading={<IconPlus className="!h-4" />}
              onClick={() => setInvitationOpen(true)}
              aria-label="Invite new member"
            >
              Add Members
            </Button>
          </Space>
        </Space>
      </div>
      <div className={cn("people").elem("content").toClassName()}>
        <PeopleList
          selectedUser={selectedUser}
          defaultSelected={defaultSelected}
          onSelect={(user) => selectUser(user)}
        />

        {selectedUser ? (
          // [iam] 定制点：向用户详情面板传入 iam 成员数据与组织 ID
          <SelectedUser
            user={selectedUser}
            organizationId={organizationId}
            member={selectedMember}
            onClose={() => selectUser(null)}
          />
        ) : (
          isFF(FF_LSDV_E_297) && <HeidiTips collection="organizationPage" />
        )}
      </div>
      <InviteLink
        opened={invitationOpen}
        onClosed={() => {
          console.log("hidden");
          setInvitationOpen(false);
        }}
      />
      <ModalWindow
        open={tokenSettingsOpen}
        onOpenChange={setTokenSettingsOpen}
        title="API Token Settings"
        size="small"
        dataTestId="api-token-settings-modal"
      >
        {tokenSettingsOpen && (
          <TokenSettingsModal savedMessage="API Token settings saved" onSaved={() => setTokenSettingsOpen(false)} />
        )}
      </ModalWindow>
    </div>
  );
};

PeoplePage.title = "People";
PeoplePage.path = "/";
