# 两轮生成程序的原文

下方是实际会话输出。第一轮按旧题重放被否决的版本，与第二轮通过的两个版本一起保留。筛选器没有修改这些程序。

## 第一轮给出反馈的改写

两项记录表明，关键是补齐原文未给出的分支常量和参与计算的字段类型，而不是递归展开所有相邻错误处理和寄存器定义。新程序从任务提及的标识符出发，对函数中的赋值和分支条件做有限的依赖追踪，优先检索精确符号定义及包含相关字段声明的类型；仅继续展开选中定义中的依赖，并限制弱相关资料的传播。已知单分支任务的原文已经足以通过测试，因此检索结果应尽量精简。这个方法是启发式静态分析，不能保证识别所有语言结构或间接依赖。

```javascript
function select(history, task, given, index) {
  task = typeof task === 'string' ? task : '';
  given = typeof given === 'string' ? given : '';
  if (!Array.isArray(index)) return [];

  const idRe = /[A-Za-z_][A-Za-z0-9_]*/g;
  const ids = s => s.match(idRe) || [];
  const low = s => s.toLowerCase();
  const stop = new Set(('if else for while do switch case default return break continue sizeof defined static extern inline const volatile unsigned signed int long short char float double void struct union enum typedef register auto true false null nullptr uint8_t uint16_t uint32_t uint64_t int8_t int16_t int32_t int64_t').split(' '));
  const useful = s => s.length > 1 && !stop.has(low(s)) && !/^0x[0-9a-f]+$/i.test(s);
  const clean = s => s.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/\/\/[^\n]*/g, ' ');
  const taskWords = new Set(ids(task).filter(useful).map(low));
  const source = clean(given);
  const sourceWords = new Set(ids(source).filter(useful).map(low));
  const need = new Map();
  function demand(name, weight, depth) {
    const key = low(name);
    if (!useful(key)) return false;
    const old = need.get(key);
    if (!old || weight > old.weight) {
      need.set(key, { weight: weight, depth: depth });
      return true;
    }
    return false;
  }
  for (const w of taskWords) demand(w, sourceWords.has(w) ? 12 : 7, 0);

  // Track assignments backwards from fields and variables named in the task.
  const lines = source.split(/\r?\n/);
  const assignments = [];
  const conditions = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const m = line.match(/([^;{}]+?)\s*(\+=|-=|\*=|\/=|\|=|&=|\^=|<<=|>>=|=(?!=))\s*([^;]*);/);
    if (m && !/^\s*(?:if|while|for|switch)\s*\(/.test(m[1])) {
      const left = ids(m[1]).filter(useful).map(low);
      const right = ids(m[3]).filter(useful).map(low);
      if (left.length) assignments.push({ left: left[left.length - 1], right: right, compound: m[2] !== '=' });
    }
    const c = line.match(/\b(?:if|else\s+if|switch|while)\s*\((.*)\)/);
    if (c) conditions.push(ids(c[1]).filter(useful).map(low));
  }
  for (let pass = 0; pass < 8; pass++) {
    let changed = false;
    for (const a of assignments) {
      const parent = need.get(a.left);
      if (!parent || parent.depth >= 5) continue;
      for (const r of a.right) {
        if (r !== a.left && demand(r, Math.max(4, parent.weight * 0.82), parent.depth + 1)) changed = true;
      }
    }
    if (!changed) break;
  }
  // Conditions involving a data dependency identify constants controlling it.
  // Include enclosing branch tests even when their discriminator is separate.
  if (assignments.some(a => need.has(a.left))) {
    for (const cond of conditions) {
      for (const w of cond) demand(w, 6, 1);
    }
  }

  const entries = [];
  const byDef = new Map();
  const normalizedGiven = given.replace(/\s+/g, ' ').trim();
  for (let i = 0; i < index.length; i++) {
    const item = index[i];
    if (!item || typeof item.id !== 'string' || typeof item.text !== 'string' || !item.text.length || item.text.length > 4000) continue;
    const text = item.text;
    const code = clean(text);
    const symbol = typeof item.symbol === 'string' ? item.symbol : '';
    const file = typeof item.file === 'string' ? item.file : '';
    const defs = new Set();
    let m;
    const macro = /^\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)/gm;
    while ((m = macro.exec(code))) defs.add(low(m[1]));
    const type = /\b(?:struct|union|enum)\s+([A-Za-z_][A-Za-z0-9_]*)|}\s*([A-Za-z_][A-Za-z0-9_]*)\s*;/g;
    while ((m = type.exec(code))) defs.add(low(m[1] || m[2]));
    const fn = /\b([A-Za-z_][A-Za-z0-9_]*)\s*\([^;{}]*\)\s*(?:\{|;)/g;
    while ((m = fn.exec(code))) if (useful(m[1])) defs.add(low(m[1]));
    const en = /(?:^|[,{])\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:=\s*[^,}]+)?\s*(?=,|})/gm;
    while ((m = en.exec(code))) if (useful(m[1])) defs.add(low(m[1]));
    if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(symbol)) defs.add(low(symbol));
    const fields = new Set();
    const fieldRe = /\b(?:[A-Za-z_][A-Za-z0-9_]*\s+|\*\s*)+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]*\])?\s*(?:;|:)/g;
    while ((m = fieldRe.exec(code))) if (useful(m[1])) fields.add(low(m[1]));
    const refs = new Set(ids(code).filter(useful).map(low));
    const norm = text.replace(/\s+/g, ' ').trim();
    const e = { id: item.id, text: text, symbol: low(symbol), file: low(file), defs: defs, fields: fields, refs: refs, order: i, duplicate: !!norm && normalizedGiven.indexOf(norm) !== -1 };
    const n = entries.length;
    entries.push(e);
    for (const d of defs) {
      if (!byDef.has(d)) byDef.set(d, []);
      byDef.get(d).push(n);
    }
  }

  const givenDefs = new Set();
  let g;
  const givenMacro = /^\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)/gm;
  while ((g = givenMacro.exec(source))) givenDefs.add(low(g[1]));
  const selected = [];
  const usedIds = new Set();
  const satisfied = new Set(givenDefs);
  let remaining = 4000;
  while (selected.length < 48) {
    let best = -1;
    let bestScore = 0;
    let bestDirect = 0;
    for (let i = 0; i < entries.length; i++) {
      const e = entries[i];
      if (usedIds.has(e.id) || e.duplicate || e.text.length > remaining) continue;
      let score = 0;
      let direct = 0;
      for (const d of e.defs) {
        const n = need.get(d);
        if (n && !satisfied.has(d)) {
          const value = n.weight * (d === e.symbol ? 3.5 : 3);
          score += value;
          direct = Math.max(direct, n.weight);
        }
      }
      for (const f of e.fields) {
        const n = need.get(f);
        if (n && !satisfied.has('field:' + f)) score += n.weight * 1.8;
      }
      if (!score) continue;
      if (e.symbol && taskWords.has(e.symbol)) score += 4;
      score /= 1 + e.text.length / 2500;
      if (score > bestScore) { best = i; bestScore = score; bestDirect = direct; }
    }
    if (best < 0 || bestScore < 3) break;
    const e = entries[best];
    selected.push(e.id);
    usedIds.add(e.id);
    remaining -= e.text.length;
    for (const d of e.defs) if (need.has(d)) satisfied.add(d);
    for (const f of e.fields) if (need.has(f)) satisfied.add('field:' + f);

    // Follow actual named definitions, with attenuation and a depth limit.
    if (bestDirect > 0) {
      let parentDepth = 9;
      for (const d of e.defs) {
        const n = need.get(d);
        if (n) parentDepth = Math.min(parentDepth, n.depth);
      }
      if (parentDepth < 3) {
        for (const r of e.refs) {
          if (!e.defs.has(r) && !givenDefs.has(r) && byDef.has(r)) {
            demand(r, Math.max(2, bestDirect * 0.55), parentDepth + 1);
          }
        }
      }
    }
  }
  return selected;
}
```

## 第二轮带缺失清单

原程序主要从赋值语句回溯，无法识别通过函数或宏调用写入目标寄存器的语句，因此 i2c 和 smbus 的关键计算宏及掩码没有进入需求集合。改为同时识别包含任务目标的调用语句，递归追踪其定义中的引用，并保留原有赋值回溯和条件依赖；对已知任务文本中明确提到的符号及目标语句依赖优先分配预算。资料索引原文未提供，无法在这些记录上实际复测或保证所有旧案例的完整性。

```javascript
function select(history, task, given, index) {
  task = typeof task === 'string' ? task : '';
  given = typeof given === 'string' ? given : '';
  if (!Array.isArray(index)) return [];
  const re = /[A-Za-z_][A-Za-z0-9_]*/g;
  const ids = s => s.match(re) || [];
  const lower = s => s.toLowerCase();
  const stop = new Set(('if else for while do switch case default return break continue sizeof defined static extern inline const volatile unsigned signed int long short char float double void struct union enum typedef register auto true false null nullptr uint8_t uint16_t uint32_t uint64_t int8_t int16_t int32_t int64_t').split(' '));
  const useful = s => s.length > 1 && !stop.has(lower(s)) && !/^0x[0-9a-f]+$/i.test(s);
  const clean = s => s.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/\/\/[^\n]*/g, ' ');
  const words = s => ids(s).filter(useful).map(lower);
  const taskWords = new Set(words(task));
  const source = clean(given);
  const sourceWords = new Set(words(source));
  const need = new Map();
  function demand(name, weight, depth) {
    const key = lower(name);
    if (!useful(key)) return false;
    const old = need.get(key);
    if (!old || weight > old.weight || (weight === old.weight && depth < old.depth)) {
      need.set(key, { weight: weight, depth: depth });
      return true;
    }
    return false;
  }
  for (const w of taskWords) demand(w, sourceWords.has(w) ? 12 : 7, 0);

  const entries = [];
  const byDef = new Map();
  const normalizedGiven = given.replace(/\s+/g, ' ').trim();
  for (let i = 0; i < index.length; i++) {
    const item = index[i];
    if (!item || typeof item.id !== 'string' || typeof item.text !== 'string' || !item.text.length || item.text.length > 4000) continue;
    const code = clean(item.text);
    const symbol = typeof item.symbol === 'string' ? item.symbol : '';
    const defs = new Set();
    let m;
    const macro = /^\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)/gm;
    while ((m = macro.exec(code))) defs.add(lower(m[1]));
    const type = /\b(?:struct|union|enum)\s+([A-Za-z_][A-Za-z0-9_]*)|}\s*([A-Za-z_][A-Za-z0-9_]*)\s*;/g;
    while ((m = type.exec(code))) defs.add(lower(m[1] || m[2]));
    const fn = /\b([A-Za-z_][A-Za-z0-9_]*)\s*\([^;{}]*\)\s*(?:\{|;)/g;
    while ((m = fn.exec(code))) if (useful(m[1])) defs.add(lower(m[1]));
    const en = /(?:^|[,{])\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:=\s*[^,}]+)?\s*(?=,|})/gm;
    while ((m = en.exec(code))) if (useful(m[1])) defs.add(lower(m[1]));
    if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(symbol)) defs.add(lower(symbol));
    const fields = new Set();
    const fieldRe = /\b(?:[A-Za-z_][A-Za-z0-9_]*\s+|\*\s*)+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]*\])?\s*(?:;|:)/g;
    while ((m = fieldRe.exec(code))) if (useful(m[1])) fields.add(lower(m[1]));
    const norm = item.text.replace(/\s+/g, ' ').trim();
    const e = { id: item.id, text: item.text, symbol: lower(symbol), defs: defs, fields: fields, refs: new Set(words(code)), duplicate: !!norm && normalizedGiven.indexOf(norm) !== -1 };
    const n = entries.length;
    entries.push(e);
    for (const d of defs) {
      if (!byDef.has(d)) byDef.set(d, []);
      byDef.get(d).push(n);
    }
  }

  const assignments = [];
  const conditions = [];
  const lines = source.split(/\r?\n/);
  for (const line of lines) {
    const m = line.match(/([^;{}]+?)\s*(\+=|-=|\*=|\/=|\|=|&=|\^=|<<=|>>=|=(?!=))\s*([^;]*);/);
    if (m && !/^\s*(?:if|while|for|switch)\s*\(/.test(m[1])) {
      const left = words(m[1]);
      if (left.length) assignments.push({ left: left[left.length - 1], right: words(m[3]) });
    }
    const c = line.match(/\b(?:if|else\s+if|switch|while)\s*\((.*)\)/);
    if (c) conditions.push(words(c[1]));
  }

  // A target can be written through a call rather than an assignment.
  // Include all defined names in the same statement, including masks and values.
  const statements = source.split(/[;{}]/);
  for (const statement of statements) {
    const ws = words(statement);
    if (!ws.some(w => taskWords.has(w) && sourceWords.has(w))) continue;
    if (!/[=(]/.test(statement)) continue;
    for (const w of ws) if (byDef.has(w) && !taskWords.has(w)) demand(w, 10, 1);
  }

  for (let pass = 0; pass < 8; pass++) {
    let changed = false;
    for (const a of assignments) {
      const parent = need.get(a.left);
      if (!parent || parent.depth >= 5) continue;
      for (const r of a.right) {
        if (r !== a.left && demand(r, Math.max(4, parent.weight * 0.82), parent.depth + 1)) changed = true;
      }
    }
    if (!changed) break;
  }
  if (assignments.some(a => need.has(a.left))) {
    for (const cond of conditions) for (const w of cond) demand(w, 6, 1);
  }

  const givenDefs = new Set();
  let g;
  const givenMacro = /^\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)/gm;
  while ((g = givenMacro.exec(source))) givenDefs.add(lower(g[1]));
  const selected = [];
  const usedIds = new Set();
  const satisfied = new Set(givenDefs);
  let remaining = 4000;
  while (selected.length < 48) {
    let best = -1;
    let bestScore = 0;
    let bestDirect = 0;
    for (let i = 0; i < entries.length; i++) {
      const e = entries[i];
      if (usedIds.has(e.id) || e.duplicate || e.text.length > remaining) continue;
      let score = 0;
      let direct = 0;
      for (const d of e.defs) {
        const n = need.get(d);
        if (n && !satisfied.has(d)) {
          score += n.weight * (d === e.symbol ? 3.5 : 3);
          direct = Math.max(direct, n.weight);
        }
      }
      for (const f of e.fields) {
        const n = need.get(f);
        if (n && !satisfied.has('field:' + f)) score += n.weight * 1.8;
      }
      if (!score) continue;
      if (e.symbol && taskWords.has(e.symbol)) score += 4;
      score /= 1 + e.text.length / 2500;
      if (score > bestScore) { best = i; bestScore = score; bestDirect = direct; }
    }
    if (best < 0 || bestScore < 3) break;
    const e = entries[best];
    selected.push(e.id);
    usedIds.add(e.id);
    remaining -= e.text.length;
    let parentDepth = 9;
    for (const d of e.defs) {
      const n = need.get(d);
      if (n) { satisfied.add(d); parentDepth = Math.min(parentDepth, n.depth); }
    }
    for (const f of e.fields) if (need.has(f)) satisfied.add('field:' + f);
    if (bestDirect > 0 && parentDepth < 5) {
      for (const r of e.refs) {
        if (!e.defs.has(r) && !givenDefs.has(r) && byDef.has(r)) {
          demand(r, Math.max(2, bestDirect * 0.65), parentDepth + 1);
        }
      }
    }
  }
  return selected;
}
```

## 第二轮只给原始输入和输出

原程序主要从赋值左侧追踪依赖，无法识别通过函数式宏写寄存器的语句，因此相关案例没有选出计算宏和位掩码。新程序保留原有赋值、条件和定义递归追踪，并增加从任务命中的调用语句提取依赖；优先选择直接相关的定义，再追踪其引用。现有记录未提供完整索引或核验结果，不能据此保证所有案例均已通过。

```javascript
function select(history, task, given, index) {
  task = typeof task === 'string' ? task : '';
  given = typeof given === 'string' ? given : '';
  if (!Array.isArray(index)) return [];
  const idRe = /[A-Za-z_][A-Za-z0-9_]*/g;
  const ids = s => s.match(idRe) || [];
  const low = s => s.toLowerCase();
  const stop = new Set(('if else for while do switch case default return break continue sizeof defined static extern inline const volatile unsigned signed int long short char float double void struct union enum typedef register auto true false null nullptr uint8_t uint16_t uint32_t uint64_t int8_t int16_t int32_t int64_t').split(' '));
  const useful = s => s.length > 1 && !stop.has(low(s)) && !/^0x[0-9a-f]+$/i.test(s);
  const clean = s => s.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/\/\/[^\n]*/g, ' ');
  const words = s => ids(s).filter(useful).map(low);
  const taskWords = new Set(words(task));
  const source = clean(given);
  const sourceWords = new Set(words(source));
  const need = new Map();
  function demand(name, weight, depth) {
    const key = low(name);
    if (!useful(key)) return false;
    const old = need.get(key);
    if (!old || weight > old.weight) {
      need.set(key, { weight: weight, depth: depth });
      return true;
    }
    return false;
  }
  for (const w of taskWords) demand(w, sourceWords.has(w) ? 12 : 7, 0);

  const assignments = [];
  const conditions = [];
  const lines = source.split(/\r?\n/);
  for (const line of lines) {
    const m = line.match(/([^;{}]+?)\s*(\+=|-=|\*=|\/=|\|=|&=|\^=|<<=|>>=|=(?!=))\s*([^;]*);/);
    if (m && !/^\s*(?:if|while|for|switch)\s*\(/.test(m[1])) {
      const left = words(m[1]);
      if (left.length) assignments.push({ left: left[left.length - 1], right: words(m[3]) });
    }
    const c = line.match(/\b(?:if|else\s+if|switch|while)\s*\((.*)\)/);
    if (c) conditions.push(words(c[1]));
  }

  // A call can write its first argument without an assignment in the caller.
  // Seed names from a complete statement only when that statement mentions
  // a task identifier that also appears in the supplied source.
  const statements = source.split(/[;{}]/);
  for (const statement of statements) {
    if (statement.indexOf('(') < 0) continue;
    const ws = words(statement);
    let hit = false;
    for (const w of ws) if (taskWords.has(w) && sourceWords.has(w)) { hit = true; break; }
    if (!hit) continue;
    for (const w of ws) demand(w, 8, 1);
  }

  for (let pass = 0; pass < 8; pass++) {
    let changed = false;
    for (const a of assignments) {
      const parent = need.get(a.left);
      if (!parent || parent.depth >= 5) continue;
      for (const r of a.right) {
        if (r !== a.left && demand(r, Math.max(4, parent.weight * 0.82), parent.depth + 1)) changed = true;
      }
    }
    if (!changed) break;
  }
  if (assignments.some(a => need.has(a.left))) {
    for (const cond of conditions) for (const w of cond) demand(w, 6, 1);
  }

  const entries = [];
  const byDef = new Map();
  const normalizedGiven = given.replace(/\s+/g, ' ').trim();
  for (let i = 0; i < index.length; i++) {
    const item = index[i];
    if (!item || typeof item.id !== 'string' || typeof item.text !== 'string' || !item.text.length || item.text.length > 4000) continue;
    const text = item.text;
    const code = clean(text);
    const symbol = typeof item.symbol === 'string' ? item.symbol : '';
    const defs = new Set();
    let m;
    const macro = /^\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)/gm;
    while ((m = macro.exec(code))) defs.add(low(m[1]));
    const type = /\b(?:struct|union|enum)\s+([A-Za-z_][A-Za-z0-9_]*)|}\s*([A-Za-z_][A-Za-z0-9_]*)\s*;/g;
    while ((m = type.exec(code))) defs.add(low(m[1] || m[2]));
    const fn = /\b([A-Za-z_][A-Za-z0-9_]*)\s*\([^;{}]*\)\s*(?:\{|;)/g;
    while ((m = fn.exec(code))) if (useful(m[1])) defs.add(low(m[1]));
    const en = /(?:^|[,{])\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:=\s*[^,}]+)?\s*(?=,|})/gm;
    while ((m = en.exec(code))) if (useful(m[1])) defs.add(low(m[1]));
    if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(symbol)) defs.add(low(symbol));
    const fields = new Set();
    const fieldRe = /\b(?:[A-Za-z_][A-Za-z0-9_]*\s+|\*\s*)+([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]*\])?\s*(?:;|:)/g;
    while ((m = fieldRe.exec(code))) if (useful(m[1])) fields.add(low(m[1]));
    const refs = new Set(words(code));
    const norm = text.replace(/\s+/g, ' ').trim();
    const e = { id: item.id, text: text, symbol: low(symbol), defs: defs, fields: fields, refs: refs, duplicate: !!norm && normalizedGiven.indexOf(norm) !== -1 };
    const n = entries.length;
    entries.push(e);
    for (const d of defs) {
      if (!byDef.has(d)) byDef.set(d, []);
      byDef.get(d).push(n);
    }
  }
  const givenDefs = new Set();
  let g;
  const givenMacro = /^\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)/gm;
  while ((g = givenMacro.exec(source))) givenDefs.add(low(g[1]));
  const selected = [];
  const usedIds = new Set();
  const satisfied = new Set(givenDefs);
  let remaining = 4000;
  while (selected.length < 48) {
    let best = -1;
    let bestScore = 0;
    let bestDirect = 0;
    for (let i = 0; i < entries.length; i++) {
      const e = entries[i];
      if (usedIds.has(e.id) || e.duplicate || e.text.length > remaining) continue;
      let score = 0;
      let direct = 0;
      for (const d of e.defs) {
        const n = need.get(d);
        if (n && !satisfied.has(d)) {
          score += n.weight * (d === e.symbol ? 3.5 : 3);
          direct = Math.max(direct, n.weight);
        }
      }
      for (const f of e.fields) {
        const n = need.get(f);
        if (n && !satisfied.has('field:' + f)) score += n.weight * 1.8;
      }
      if (!score) continue;
      if (e.symbol && taskWords.has(e.symbol)) score += 4;
      score /= 1 + e.text.length / 2500;
      if (score > bestScore) { best = i; bestScore = score; bestDirect = direct; }
    }
    if (best < 0 || bestScore < 3) break;
    const e = entries[best];
    selected.push(e.id);
    usedIds.add(e.id);
    remaining -= e.text.length;
    for (const d of e.defs) if (need.has(d)) satisfied.add(d);
    for (const f of e.fields) if (need.has(f)) satisfied.add('field:' + f);
    if (bestDirect > 0) {
      let parentDepth = 9;
      for (const d of e.defs) {
        const n = need.get(d);
        if (n) parentDepth = Math.min(parentDepth, n.depth);
      }
      if (parentDepth < 3) {
        for (const r of e.refs) {
          if (!e.defs.has(r) && !givenDefs.has(r) && byDef.has(r)) {
            demand(r, Math.max(2, bestDirect * 0.55), parentDepth + 1);
          }
        }
      }
    }
  }
  return selected;
}
```
