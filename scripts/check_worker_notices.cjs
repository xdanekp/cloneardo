// Check the generated artifact: source comments alone do not prove bundling kept them.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

function normalize(text) {
  return text.replace(/^\s*\*\s?/gm, '').replace(/\s+/g, ' ').trim();
}

function checkWorkerNotices(bundle) {
  const notice = fs.readFileSync(path.join(__dirname, '../licenses/Cloudflare-MIT.txt'), 'utf8');
  assert.ok(normalize(bundle).includes(normalize(notice)),
    'Generated Worker is missing the complete Cloudflare MIT notice.');
}

if (require.main === module) {
  const file = process.argv[2];
  assert.ok(file, 'Usage: node scripts/check_worker_notices.cjs path/to/worker.js');
  checkWorkerNotices(fs.readFileSync(file, 'utf8'));
  console.log('Generated Worker retains the complete Cloudflare MIT notice.');
}

module.exports = {checkWorkerNotices};
