// Sets the version in package.json for a release build. Uses the version already there if
// it's newer than the latest release (passed as "v1.2.3"), otherwise the next patch version.
const fs = require("fs");

const pkg = JSON.parse(fs.readFileSync("package.json", "utf8"));
const parse = (version) => version.replace(/^v/, "").split(".").map(Number);
const latest = process.argv[2];

if (latest) {
  const [a, b] = [parse(pkg.version), parse(latest)];
  const i = a.findIndex((n, k) => n !== b[k]);
  if (i < 0 || a[i] < b[i]) pkg.version = `${b[0]}.${b[1]}.${b[2] + 1}`;
}
fs.writeFileSync("package.json", JSON.stringify(pkg, null, 2) + "\n");
console.log(`Releasing v${pkg.version}`);
