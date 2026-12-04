const { test } = require('node:test');
const assert = require('node:assert/strict');
const notify = require('../notify-deploy-failure.cjs');

function fixture(issues = []) {
  const created = [];
  const context = {
    repo: { owner: 'example', repo: 'service' }, ref: 'refs/heads/main',
    sha: 'a'.repeat(40), runId: 123, actor: 'operator', serverUrl: 'https://github.com',
  };
  const github = {
    paginate: async (_fn, options) => {
      assert.equal(options.state, 'open');
      assert.equal(options.per_page, 100);
      return issues;
    },
    rest: { issues: {
      listForRepo: () => {},
      create: async input => {
        created.push(input);
        return { data: { html_url: 'https://github.com/example/service/issues/1' } };
      },
    } },
  };
  return { github, context, core: { info: () => {} }, created };
}

test('records an actionable incident without any webhook secret', async () => {
  const f = fixture();
  await notify(f);
  assert.equal(f.created.length, 1);
  assert.match(f.created[0].body, /@operator/);
  assert.match(f.created[0].body, /actions\/runs\/123/);
  assert.match(f.created[0].body, /Do not assume the previous version/);
  assert.equal(f.created[0].owner, 'example');
});

test('a retried failed run does not create duplicate incidents', async () => {
  const f = fixture([{ title: '[deploy] main failed (123)',
    user: { type: 'Bot', login: 'github-actions[bot]' }, html_url: 'existing' }]);
  assert.equal(await notify(f), 'existing');
  assert.equal(f.created.length, 0);
});

test('unrelated runs, human content and pull requests cannot suppress the alert', async () => {
  const f = fixture([
    { title: '[deploy] main failed (122)', user: { login: 'github-actions[bot]' } },
    { title: '[deploy] main failed (123)', user: { login: 'human' } },
    { title: '[deploy] main failed (123)', user: { login: 'github-actions[bot]' }, pull_request: {} },
  ]);
  await notify(f);
  assert.equal(f.created.length, 1);
});

test('API errors fail the step instead of claiming delivery', async () => {
  const f = fixture();
  f.github.rest.issues.create = async () => { throw new Error('permission denied'); };
  await assert.rejects(notify(f), /permission denied/);
});
