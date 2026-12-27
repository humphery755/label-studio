/**
 * IAM 强制层浏览器级回归：准入拦截页与管理入口可见性。
 *
 * 前置：Django dev server 在 :8080 运行且已执行 seed/seed_iam.py。
 * 登录走表单端点（/user/login/），session cookie 由 cy.request 保留。
 */

const PASSWORD = 'iam-e2e-password-2026';

const USERS = {
  admin: 'iam-e2e-admin@example.com',
  annotator: 'iam-e2e-annotator@example.com',
  pending: 'iam-e2e-pending@example.com',
  outsider: 'iam-e2e-outsider@example.com',
} as const;

const login = (email: string, password: string) => {
  cy.request('/user/login/').then(() => {
    cy.getCookie('csrftoken').then((cookie) => {
      // 登录成功是 302；cy.request 默认跟随重定向会追到 /projects/ 并触发准入中间件，
      // 必须停掉跟随，让后续 cy.visit 用 cookie jar 里的 session 访问
      cy.request({
        method: 'POST',
        url: '/user/login/',
        form: true,
        followRedirect: false,
        body: {
          email,
          password,
          persist_session: 'true',
          csrfmiddlewaretoken: cookie?.value,
        },
      }).then((response) => {
        expect(response.status).to.equal(302);
      });
    });
  });
};

describe('IAM 准入拦截', () => {
  it('待批准用户登录后看到待批准页', () => {
    login(USERS.pending, PASSWORD);
    // 准入中间件对未批准用户返回 403 页面，这正是断言目标
    cy.visit('/projects/', { failOnStatusCode: false });
    cy.contains('账号待管理员批准').should('exist');
    cy.get('a[href="/logout"]').should('exist');
  });

  it('无组织用户登录后看到未加入组织页', () => {
    login(USERS.outsider, PASSWORD);
    cy.visit('/projects/', { failOnStatusCode: false });
    cy.contains('账号尚未加入任何组织').should('exist');
    cy.get('a[href="/logout"]').should('exist');
  });
});

describe('OIDC SSO 入口', () => {
  it('配置了 IdP 的组织在登录页渲染企业登录链接', () => {
    cy.visit('/user/login/');
    cy.contains('使用企业账号登录').should('exist');
  });
});

describe('IAM 管理入口可见性', () => {
  it('组织管理员在项目列表可见全部组织项目', () => {
    login(USERS.admin, PASSWORD);
    cy.visit('/projects/');
    // [iam] U14 后 seed 带了项目，空态不再触发；管理可见性以项目出现为准
    cy.contains('uma-e2e').should('exist');
  });

  it('标注员不可见创建项目入口', () => {
    login(USERS.annotator, PASSWORD);
    cy.visit('/projects/');
    // [iam] U14 后 annotator 经部门继承可见 uma-e2e；此处只断言无创建入口
    cy.contains('Create Project').should('not.exist');
  });
});

describe('部门层级（Org Units）', () => {
  it('组织结构页渲染部门树', () => {
    login(USERS.admin, PASSWORD);
    // Settings 是项目级页签：取项目 id 后访问 /projects/<pid>/settings/org-units
    cy.request('/api/projects/?page_size=all').then((response) => {
      const project = response.body['results'].find((p: { title: string }) => p.title === 'uma-e2e');
      cy.visit(`/projects/${project.id}/settings/org-units`);
      cy.contains('交付部').should('exist');
      cy.contains('一科').should('exist');
      cy.contains('二科').should('exist');
    });
  });

  it('标注员经部门继承可见挂载项目并可标注提交', () => {
    login(USERS.annotator, PASSWORD);
    // 继承可见：annotator ∈ 交付部，项目挂在一科 → 项目列表出现 uma-e2e
    cy.request('/api/projects/?page_size=all').then((response) => {
      const project = response.body['results'].find((p: { title: string }) => p.title === 'uma-e2e');
      expect(project, '继承可见：应看到一科挂载的 uma-e2e').to.exist;

      // 继承不只是可见：项目详情 200
      cy.request(`/api/projects/${project.id}/`).its('status').should('eq', 200);

      // 取任务并提交一次标注（2xx）——统管语义的全链路证据
      cy.request(`/api/tasks/?project=${project.id}`).then((tasks) => {
        const taskId =
          tasks.body['task_ids']?.[0] ??
          tasks.body['tasks']?.[0]?.id ??
          Object.keys(tasks.body['tasks'] ?? {})[0];
        expect(taskId, '任务取数').to.exist;
        cy.request({
          method: 'POST',
          url: `/api/tasks/${taskId}/annotations/`,
          body: {
            result: [{ from_name: 'choice', to_name: 'text', type: 'choices', value: { choices: ['a'] } }],
            was_cancelled: false,
          },
        }).its('status').should('be.oneOf', [200, 201]);
      });
    });
  });
});
