export const API_CONFIG = {
  gateway: `${window.APP_SETTINGS.hostname}/api`,
  endpoints: {
    // Users
    users: "/users",
    updateUser: "PATCH:/users/:pk",
    updateUserAvatar: "POST:/users/:pk/avatar",
    deleteUserAvatar: "DELETE:/users/:pk/avatar",
    me: "/current-user/whoami",
    hotkeys: "GET:/current-user/hotkeys/",
    updateHotkeys: "PATCH:/current-user/hotkeys/",

    // Organization
    memberships: "/organizations/:pk/memberships",
    userMemberships: "/organizations/:pk/memberships/:userPk",
    inviteLink: "/invite",
    resetInviteLink: "POST:/invite/reset-token",

    // [iam] 定制点
    iamOrganizations: "/organizations",
    iamSwitchOrganization: "POST:/iam/organizations/:pk/switch",
    iamOrgMembers: "/iam/organizations/:pk/members",
    iamAddOrgMember: "POST:/iam/organizations/:pk/members",
    iamMemberApprove: "POST:/iam/organizations/:pk/members/:userPk/approve",
    iamMemberRevoke: "POST:/iam/organizations/:pk/members/:userPk/revoke",
    iamMemberRole: "PATCH:/iam/organizations/:pk/members/:userPk/role",
    iamRemoveMember: "DELETE:/organizations/:pk/memberships/:userPk",
    iamProjectMembers: "/projects/:pk/iam/members",
    iamAddProjectMember: "POST:/projects/:pk/iam/members",
    iamDeleteProjectMember: "DELETE:/projects/:pk/iam/members/:memberPk",
    iamIdp: "/iam/organizations/:pk/idp",
    iamIdpSave: "PUT:/iam/organizations/:pk/idp",
    iamIdpClaims: "/iam/organizations/:pk/idp/claims",
    iamIdpClaimAdd: "POST:/iam/organizations/:pk/idp/claims",
    iamIdpClaimDelete: "DELETE:/iam/organizations/:pk/idp/claims/:rowId",
    iamIdpGroups: "/iam/organizations/:pk/idp/groups",
    iamIdpGroupAdd: "POST:/iam/organizations/:pk/idp/groups",
    iamIdpGroupDelete: "DELETE:/iam/organizations/:pk/idp/groups/:rowId",
    iamUnits: "/iam/organizations/:pk/units",
    iamUnitSave: "PATCH:/iam/organizations/:pk/units/:unitId",
    iamUnitDelete: "DELETE:/iam/organizations/:pk/units/:unitId",
    iamUnitProjects: "/iam/organizations/:pk/units/:unitId/projects",
    iamUnitProjectDelete: "DELETE:/iam/organizations/:pk/units/:unitId/projects/:projectId",
    iamUnitMembers: "/iam/organizations/:pk/units/:unitId/members",
    iamUnitMemberDelete: "DELETE:/iam/organizations/:pk/units/:unitId/members/:userId",
    iamAudit: "/iam/organizations/:pk/audit",
    iamAccess: "/iam/organizations/:pk/access",

    // Project
    projects: "/projects",
    project: "/projects/:pk",
    updateProject: "PATCH:/projects/:pk",
    createProject: "POST:/projects",
    deleteProject: "DELETE:/projects/:pk",
    projectResetCache: "POST:/projects/:pk/summary/reset",

    // Presigning
    presignUrlForTask: "/../tasks/:taskID/presign",
    presignUrlForProject: "/../projects/:projectId/presign",

    // Config and Import
    configTemplates: "/templates",
    validateConfig: "POST:/projects/:pk/validate",
    createSampleTask: "POST:/projects/:pk/sample-task",
    fileUploads: "/projects/:pk/file-uploads",
    deleteFileUploads: "DELETE:/projects/:pk/file-uploads",
    importFiles: "POST:/projects/:pk/import",
    reimportFiles: "POST:/projects/:pk/reimport",
    dataSummary: "/projects/:pk/summary",

    // DM
    deleteTabs: "DELETE:/dm/views/reset",

    // Storages
    listStorages: "/storages/:target?",
    storageTypes: "/storages/:target?/types",
    createStorage: "POST:/storages/:target?/:type",
    deleteStorage: "DELETE:/storages/:target?/:type/:pk",
    updateStorage: "PATCH:/storages/:target?/:type/:pk",
    syncStorage: "POST:/storages/:target?/:type/:pk/sync",
    validateStorage: "POST:/storages/:target?/:type/validate",
    storageFiles: "POST:/storages/:target?/:type/files",

    // ML
    mlBackends: "GET:/ml",
    mlBackend: "GET:/ml/:pk",
    addMLBackend: "POST:/ml",
    updateMLBackend: "PATCH:/ml/:pk",
    deleteMLBackend: "DELETE:/ml/:pk",
    trainMLBackend: "POST:/ml/:pk/train",
    predictWithML: "POST:/ml/:pk/predict/test",
    projectModelVersions: "/projects/:pk/model-versions",
    deletePredictions: "DELETE:/projects/:pk/model-versions",
    modelVersions: "/ml/:pk/versions",
    mlInteractive: "POST:/ml/:pk/interactive-annotating",

    // Export
    export: "/projects/:pk/export",
    previousExports: "/projects/:pk/export/files",
    exportFormats: "/projects/:pk/export/formats",

    // Version
    version: "/version",

    // Webhook
    webhooks: "/webhooks",
    webhook: "/webhooks/:pk",
    updateWebhook: "PATCH:/webhooks/:pk",
    createWebhook: "POST:/webhooks",
    deleteWebhook: "DELETE:/webhooks/:pk",
    webhooksInfo: "/webhooks/info",

    // Product tours
    getProductTour: "GET:/current-user/product-tour",
    updateProductTour: "PATCH:/current-user/product-tour",

    // Tokens
    accessTokenList: "GET:/token",
    accessTokenGetRefreshToken: "POST:/token",
    accessTokenRevoke: "POST:/token/blacklist",

    accessTokenSettings: "GET:/jwt/settings",
    accessTokenUpdateSettings: "POST:/jwt/settings",

    // FSM
    fsmStateHistory: "GET:/fsm/entities/:entityType/:entityId/history",
  },
  alwaysExpectJSON: false,
};
