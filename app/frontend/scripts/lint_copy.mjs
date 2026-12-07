import fs from 'node:fs';
import path from 'node:path';

const FORBIDDEN = [
  'ai is thinking',
  'ai magic',
  'smart ai',
  'powered by ai',
  'ai analyzing',
  'welcome to ai',
  'intelligence detected',
  'neural engine',
  'deep learning magic',
];

const srcRoot = path.resolve(process.cwd(), 'src');
const indexHtml = path.resolve(process.cwd(), 'index.html');

function walk(dir) {
  let out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out = out.concat(walk(full));
    else if (/\.(ts|tsx|css|html)$/.test(entry.name)) out.push(full);
  }
  return out;
}

const files = [...walk(srcRoot), indexHtml].filter((f) => fs.existsSync(f));
const violations = [];

for (const file of files) {
  const text = fs.readFileSync(file, 'utf8').toLowerCase();
  for (const phrase of FORBIDDEN) {
    if (text.includes(phrase)) {
      violations.push({ file, phrase });
    }
  }
}

if (violations.length > 0) {
  console.error('UI QA GATE FAILED — Forbidden decorative copy detected:');
  for (const v of violations) console.error(`  - "${v.phrase}" in ${v.file}`);
  process.exit(1);
}

console.log(`UI QA COPY LINT PASSED: ${files.length} files scanned, 0 forbidden phrases found.`);
