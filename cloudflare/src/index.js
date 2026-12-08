// Dispatch the outage-scraper GitHub Actions workflows on a schedule.
async function dispatch(env, spec) {
  const [repo, workflow] = spec.split(":");
  const response = await fetch(
    `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "outage-scraper-trigger",
      },
      body: JSON.stringify({ ref: "main" }),
    },
  );
  if (response.status !== 204) {
    throw new Error(`${spec}: HTTP ${response.status} ${await response.text()}`);
  }
  return spec;
}

export default {
  async scheduled(event, env, ctx) {
    const results = await Promise.allSettled(
      env.WORKFLOWS.split(",").map((spec) => dispatch(env, spec.trim())),
    );
    for (const result of results) {
      if (result.status === "rejected") console.error(result.reason.message);
      else console.log(`dispatched ${result.value}`);
    }
    if (results.some((r) => r.status === "rejected")) {
      throw new Error("one or more dispatches failed");
    }
  },
};
