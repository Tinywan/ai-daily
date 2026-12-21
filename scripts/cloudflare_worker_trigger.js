/**
 * Cloudflare Workers Cron Trigger — 准点触发 GitHub Actions workflow_dispatch
 *
 * 部署步骤（免费额度足够每天触发 1 次）：
 *   1. 在 GitHub 生成 Fine-grained PAT（仅授权仓库 Tinywan/ai-daily，权限 Actions: Read and write）。
 *   2. 创建 wrangler.toml：
 *        name = "ai-daily-trigger"
 *        main = "scripts/cloudflare_worker_trigger.js"
 *        compatibility_date = "2025-01-01"
 *        [triggers]
 *        crons = ["15 23 * * *"]  # UTC 23:15 = 北京时间 07:15
 *   3. 执行：
 *        npx wrangler secret put GH_TOKEN
 *        npx wrangler deploy
 */

export default {
  async scheduled(_event, env, ctx) {
    const owner = env.GH_OWNER || "Tinywan";
    const repo = env.GH_REPO || "ai-daily";
    const workflow = env.GH_WORKFLOW || "daily.yml";
    const ref = env.GH_REF || "main";

    const url = `https://api.github.com/repos/${owner}/${repo}/actions/workflows/${workflow}/dispatches`;
    const run = fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "ai-daily-cloudflare-cron",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref }),
    }).then(async (resp) => {
      if (!resp.ok) {
        const text = await resp.text();
        console.error(`GitHub dispatch failed: ${resp.status} ${text}`);
      } else {
        console.log(`Dispatched ${owner}/${repo} ${workflow}@${ref}: ${resp.status}`);
      }
    });

    ctx.waitUntil(run);
  },
};
