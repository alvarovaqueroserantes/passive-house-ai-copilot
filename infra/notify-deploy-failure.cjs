// Called by actions/github-script. No logs, environment or secrets in the issue.
module.exports = async ({ github, context, core }) => {
  const branch = context.ref.replace(/^refs\/heads\//, '');
  const marker = `<!-- platform-deploy-failure:${context.runId} -->`;
  const title = `[deploy] ${branch} failed (${context.runId})`;
  const runUrl = `${context.serverUrl}/${context.repo.owner}/${context.repo.repo}/actions/runs/${context.runId}`;
  const issues = await github.paginate(github.rest.issues.listForRepo, {
    ...context.repo, state: 'open', per_page: 100,
  });
  const existing = issues.find(issue => !issue.pull_request
    && issue.user?.login === 'github-actions[bot]' && issue.title === title);
  if (existing) {
    core.info(`Failure already recorded: ${existing.html_url}`);
    return existing.html_url;
  }
  const mention = /^[a-zA-Z0-9-]+$/.test(context.actor) ? `@${context.actor} ` : '';
  const { data } = await github.rest.issues.create({
    ...context.repo,
    title,
    body: `${marker}\n${mention}the deployment failed.\n\n`
      + `- Branch: \`${branch}\`\n- Commit: \`${context.sha}\`\n`
      + `- [Deployment logs](${runUrl})\n\n`
      + 'A-18: inspect the failing step and verify production health/readiness. '
      + 'Do not assume the previous version is still running. '
      + 'Close after recovery and external verification.\n\n'
      + 'This GitHub incident is recorded independently of the optional external webhook.',
  });
  core.info(`Deployment incident recorded: ${data.html_url}`);
  return data.html_url;
};
