// GitHub assets only: no npm publication or release commits back to master.
export default {
  branches: ["master"],
  tagFormat: "v${version}",
  plugins: [
    ["@semantic-release/commit-analyzer", {
      preset: "conventionalcommits",
      releaseRules: [
        { breaking: true, release: "minor" },
        { type: "feat", release: "patch" },
      ],
    }],
    ["@semantic-release/release-notes-generator", { preset: "conventionalcommits" }],
    ["@semantic-release/exec", {
      prepareCmd: "./scripts/prepare-release.sh ${nextRelease.version}",
    }],
    ["@semantic-release/github", {
      assets: [
        { path: "dist/github/*.tar.gz", label: "Linux x86-64 bundle (Python 3.10+)" },
        { path: "dist/github/*.tar.gz.sha256", label: "SHA-256 checksum" },
      ],
      successComment: false,
      failComment: false,
      failTitle: false,
      releasedLabels: false,
    }],
  ],
};
