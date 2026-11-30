(function (global) {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const number = value => Number(value).toLocaleString('ru-RU', { maximumFractionDigits: 0 });
  const money = value => Number.isFinite(value) && value > 0 ? '$ ' + number(value) : '—';
  const pct = value => Number.isFinite(value) ? (value > 0 ? '+' : '') + value.toLocaleString('ru-RU', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + '%' : '—';
  const signed = value => Number.isFinite(value) ? (value > 0 ? '+' : value < 0 ? '−' : '') + '$ ' + number(Math.abs(value)) : '—';
  const median = values => {
    if (!values.length) return null;
    const sorted = values.slice().sort((a, b) => a - b), middle = Math.floor(sorted.length / 2);
    return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
  };
  const labels = ['Студия', '1 спальня', '2 спальни'];
  function sourceURL(project, field) {
    const check = project?.fieldChecks?.[field];
    return check?.source || check?.url || project?.links?.[0]?.url || '';
  }
  function safeURL(value) {
    try { const u = new URL(value); return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : ''; }
    catch (_) { return ''; }
  }
  function sourceKey(value) {
    const safe = safeURL(value);
    if (!safe) return '';
    const u = new URL(safe);
    return u.origin.toLowerCase() + u.pathname.replace(/\/+$/, '');
  }
  function observed(project, field, value) {
    const state = project?.fieldChecks?.[field];
    return Boolean(state?.status === 'confirmed' && typeof value === 'number' && Number.isFinite(value) && value > 0);
  }
  function stock(project) {
    const value = project?.availability?.availableTotal;
    const check = project?.fieldChecks?.['availability.availableTotal'] || project?.fieldChecks?.availability;
    const status = check?.status || project?.availability?.status;
    return status === 'confirmed' && typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null;
  }
  function dataOf(snapshot) { return Array.isArray(snapshot) ? snapshot : Array.isArray(snapshot?.projects) ? snapshot.projects : []; }
  function compare(before, after, options = {}) {
    const typology = Number.isInteger(Number(options.typology)) && Number(options.typology) >= 0 && Number(options.typology) < 3 ? Number(options.typology) : 1;
    const field = 'prices.' + typology;
    const previous = new Map(dataOf(before).map(p => [String(p.id), p]));
    const current = new Map(dataOf(after).map(p => [String(p.id), p]));
    const ids = [...new Set([...previous.keys(), ...current.keys()])];
    const rows = ids.map(id => {
      const a = previous.get(id), b = current.get(id), p = b || a;
      const first = a?.prices?.[typology], second = b?.prices?.[typology];
      const beforeSource = sourceURL(a, field), afterSource = sourceURL(b, field);
      let reason = '';
      if (!a) reason = 'Проекта нет в раннем снимке';
      else if (!b) reason = 'Проекта нет в позднем снимке';
      else if (!observed(a, field, first)) reason = 'Ранняя цена не подтверждена или отсутствует';
      else if (!observed(b, field, second)) reason = 'Поздняя цена не подтверждена или отсутствует';
      else if ((a.currency && a.currency !== 'USD') || (b.currency && b.currency !== 'USD')) reason = 'Валюта цены отличается от USD';
      else if (!sourceKey(beforeSource) || !sourceKey(afterSource)) reason = 'Не указан проверяемый источник цены';
      else if (sourceKey(beforeSource) !== sourceKey(afterSource)) reason = 'Изменился источник цены';
      const deltaUSD = reason ? null : second - first;
      const deltaPercent = reason ? null : deltaUSD / first * 100;
      const beforeAvailable = stock(a), afterAvailable = stock(b);
      let availabilityReason = '';
      if (beforeAvailable === null || afterAvailable === null) availabilityReason = 'Нет точных данных';
      else if (sourceKey(sourceURL(a, 'availability.availableTotal')) !== sourceKey(sourceURL(b, 'availability.availableTotal'))) availabilityReason = 'Изменился источник наличия';
      return {
        id: p?.id ?? id, name: p?.name || 'Проект ' + id, address: p?.address || '',
        before: typeof first === 'number' && first > 0 ? first : null,
        after: typeof second === 'number' && second > 0 ? second : null,
        beforeConfirmed: observed(a, field, first), afterConfirmed: observed(b, field, second),
        beforeCheckedAt: a?.fieldChecks?.[field]?.checkedAt || null,
        afterCheckedAt: b?.fieldChecks?.[field]?.checkedAt || null,
        beforeSource, afterSource, comparable: !reason, reason,
        deltaUSD, deltaPercent,
        direction: reason ? 'unavailable' : Math.abs(deltaUSD) < 0.005 ? 'unchanged' : deltaUSD > 0 ? 'up' : 'down',
        availability: { before: beforeAvailable, after: afterAvailable, comparable: !availabilityReason, delta: availabilityReason ? null : afterAvailable - beforeAvailable, reason: availabilityReason }
      };
    }).sort((a, b) => Number(a.id) - Number(b.id) || a.name.localeCompare(b.name, 'ru'));
    const comparable = rows.filter(r => r.comparable);
    const stocks = rows.filter(r => r.availability.comparable);
    return {
      typology, field, rows, summary: {
        total: rows.length, comparable: comparable.length, excluded: rows.length - comparable.length,
        medianPercent: median(comparable.map(r => r.deltaPercent)),
        beforeMedianUSD: median(comparable.map(r => r.before)), afterMedianUSD: median(comparable.map(r => r.after)),
        up: comparable.filter(r => r.direction === 'up').length,
        down: comparable.filter(r => r.direction === 'down').length,
        unchanged: comparable.filter(r => r.direction === 'unchanged').length,
        availabilityProjects: stocks.length,
        beforeAvailable: stocks.length ? stocks.reduce((n, r) => n + r.availability.before, 0) : null,
        afterAvailable: stocks.length ? stocks.reduce((n, r) => n + r.availability.after, 0) : null
      }
    };
  }
  function timestamp(snapshot) { return snapshot?.meta?.snapshotCreatedAt || snapshot?.meta?.checkedAt || snapshot?.meta?.createdAt || ''; }
  function snapshotKey(snapshot, index) { return String(snapshot?.meta?.version || snapshot?.meta?.versionId || timestamp(snapshot) || 'snapshot-' + index); }
  function dateLabel(iso) {
    if (!iso) return 'Дата не указана';
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? String(iso) : new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Europe/Lisbon' }).format(d);
  }
  function normaliseSnapshots(snapshots, baseline) {
    let result = Array.isArray(snapshots) ? snapshots.filter(s => dataOf(s).length) : [];
    if (!result.length && baseline && dataOf(baseline).length) result = [baseline];
    return result.slice().sort((a, b) => {
      const da = Date.parse(timestamp(a)), db = Date.parse(timestamp(b));
      return (Number.isFinite(da) ? da : 0) - (Number.isFinite(db) ? db : 0);
    });
  }
  function chart(summary, earlier, later) {
    if (!summary.comparable) return '<div class="analytics-empty">Для графика нужны подтверждённые цены одного типа хотя бы одного проекта в двух снимках.</div>';
    const a = summary.beforeMedianUSD, b = summary.afterMedianUSD, maximum = Math.max(a, b) * 1.15;
    const y = n => 180 - n / maximum * 140;
    return `<svg class="analytics-chart" viewBox="0 0 640 230" role="img" aria-label="Медиана опубликованных минимальных цен одного и того же набора проектов: ${esc(money(a))} и ${esc(money(b))}"><line x1="60" y1="180" x2="580" y2="180" stroke="#cbd7ce"/><line x1="150" y1="${y(a)}" x2="490" y2="${y(b)}" stroke="#126d62" stroke-width="3"/><circle cx="150" cy="${y(a)}" r="6" fill="#126d62"/><circle cx="490" cy="${y(b)}" r="6" fill="#126d62"/><text x="150" y="${y(a) - 16}" text-anchor="middle">${esc(money(a))}</text><text x="490" y="${y(b) - 16}" text-anchor="middle">${esc(money(b))}</text><text x="150" y="208" text-anchor="middle" class="chart-date">${esc(dateLabel(timestamp(earlier)))}</text><text x="490" y="208" text-anchor="middle" class="chart-date">${esc(dateLabel(timestamp(later)))}</text></svg><p class="micro">Медиана минимальных цен в USD по одному и тому же набору из ${summary.comparable} проектов. Линия соединяет два снимка и не описывает движение между ними. Процент выше — медиана процентных изменений отдельных проектов; он может отличаться от изменения этих двух медиан.</p>`;
  }
  function priceCell(value, confirmed, checkedAt) {
    const when = checkedAt && /T00:00:00Z$/.test(checkedAt) ? new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeZone: 'Europe/Lisbon' }).format(new Date(checkedAt)) : dateLabel(checkedAt);
    return `${money(value)}<small>${confirmed ? 'Подтверждено' : 'Не подтверждено'}${checkedAt ? '<br>' + esc(when) : ''}</small>`;
  }
  function sourceLink(value) {
    const safe = safeURL(value);
    return safe ? `<a href="${esc(safe)}" target="_blank" rel="noopener noreferrer">Источник ↗</a>` : '';
  }
  function render({ snapshots = [], baseline, onSelect } = {}) {
    const section = global.document?.getElementById('analyticsView');
    if (!section) return null;
    const oldBefore = section.querySelector('#analyticsBefore')?.value;
    const oldAfter = section.querySelector('#analyticsAfter')?.value;
    const oldType = section.querySelector('#analyticsType')?.value || '1';
    const list = normaliseSnapshots(snapshots, baseline);
    const keys = list.map(snapshotKey);
    const choose = (key, fallback) => keys.includes(key) ? key : keys[fallback];
    let beforeKey = choose(oldBefore, 0), afterKey = choose(oldAfter, Math.max(0, list.length - 1));
    if (keys.length > 1 && beforeKey === afterKey) { beforeKey = keys[0]; afterKey = keys.at(-1); }
    const opts = selected => list.map((s, i) => `<option value="${esc(keys[i])}"${keys[i] === selected ? ' selected' : ''}>${esc(dateLabel(timestamp(s)))} · ${esc(s.meta?.version || s.meta?.versionId || String(i + 1))}</option>`).join('');
    section.classList.add('analytics-view');
    section.innerHTML = `<div class="analytics-heading"><div><p class="eyebrow">ДИНАМИКА КАТАЛОГА</p><h2>Как менялись опубликованные цены</h2></div><p class="micro">Время снимков и проверок — Europe/Lisbon.</p></div><p class="context">Сравниваем минимальные цены одного типа квартиры у одних и тех же проектов и продавцов. Это изменение публичных предложений, а не оценка роста стоимости одной и той же квартиры. Сохранённые без повторного подтверждения цены в расчёт не входят.</p><div class="analytics-controls"><label>Ранний снимок<select id="analyticsBefore">${opts(beforeKey)}</select></label><label>Поздний снимок<select id="analyticsAfter">${opts(afterKey)}</select></label><label>Тип квартиры<select id="analyticsType">${labels.map((v, i) => `<option value="${i}"${String(i) === oldType ? ' selected' : ''}>${esc(v)}</option>`).join('')}</select></label></div><div id="analyticsResults" aria-live="polite"></div>`;
    function update() {
      const out = section.querySelector('#analyticsResults');
      if (list.length < 2) { out.innerHTML = '<div class="analytics-empty"><h3>Нужны два снимка данных</h3><p>Пока доступен один снимок или данные ещё загружаются. После добавления следующего CSV можно будет сравнить подтверждённые цены. Историю и число свободных квартир из одного снимка восстановить нельзя.</p></div>'; return; }
      const ai = keys.indexOf(section.querySelector('#analyticsBefore').value), bi = keys.indexOf(section.querySelector('#analyticsAfter').value);
      if (ai === bi) { out.innerHTML = '<div class="analytics-empty">Выберите два разных снимка.</div>'; return; }
      const start = Math.min(ai, bi), end = Math.max(ai, bi), a = list[start], b = list[end];
      const result = compare(a, b, { typology: Number(section.querySelector('#analyticsType').value) }), s = result.summary;
      const orderedNote = ai > bi ? '<p class="micro">Для расчёта снимки упорядочены по времени: более ранний сравнивается с более поздним.</p>' : '';
      out.innerHTML = `${orderedNote}<div class="analytics-stats"><article><span>Сопоставимые проекты</span><strong>${s.comparable}<em> / ${s.total}</em></strong><small>${s.excluded} исключено из расчёта</small></article><article><span>Медиана изменения цены</span><strong>${pct(s.medianPercent)}</strong><small>по сопоставимым проектам</small></article><article><span>Выросли / снизились / без изменений</span><strong>${s.up} / ${s.down} / ${s.unchanged}</strong><small>число проектов, не квартир</small></article></div><div class="analytics-chart-panel"><h3>Минимальные цены: ${esc(labels[result.typology].toLowerCase())}</h3>${chart(s, a, b)}</div><div class="analytics-stock"><h3>Доступность квартир</h3>${s.availabilityProjects ? `<p>Точные опубликованные остатки сопоставлены для ${s.availabilityProjects} проектов: <b>${s.beforeAvailable} → ${s.afterAvailable}</b> квартир. Это только проекты с подтверждённым числом квартир в обоих снимках.</p>` : '<p>Нет точных данных для сравнения наличия. Число проектов, объявлений и опубликованных цен не считается числом доступных квартир.</p>'}</div><div class="analytics-table-wrap"><table class="analytics-table"><caption>Все проекты: ${esc(labels[result.typology])}. Цены в USD.</caption><thead><tr><th>Проект</th><th>Ранняя цена от</th><th>Поздняя цена от</th><th>Изменение, USD</th><th>Изменение, %</th><th>Статус сравнения</th><th>Квартир доступно</th></tr></thead><tbody>${result.rows.map(r => `<tr><td>${typeof onSelect === 'function' ? `<button type="button" class="analytics-project" data-analytics-project="${esc(r.id)}">${esc(r.name)}</button>` : `<b>${esc(r.name)}</b>`}<small>${esc(r.address)}</small>${sourceLink(r.afterSource || r.beforeSource)}</td><td>${priceCell(r.before, r.beforeConfirmed, r.beforeCheckedAt)}</td><td>${priceCell(r.after, r.afterConfirmed, r.afterCheckedAt)}</td><td>${signed(r.deltaUSD)}</td><td>${pct(r.deltaPercent)}</td><td><span class="analytics-status ${r.comparable ? 'comparable' : ''}">${r.comparable ? 'Сопоставимо' : esc(r.reason)}</span></td><td>${r.availability.comparable ? `${r.availability.before} → ${r.availability.after}` : esc(r.availability.reason)}</td></tr>`).join('')}</tbody></table></div>`;
      if (typeof onSelect === 'function') out.querySelectorAll('[data-analytics-project]').forEach(button => button.addEventListener('click', () => {
        const row = result.rows.find(r => String(r.id) === button.dataset.analyticsProject);
        if (row) onSelect(row.id);
      }));
    }
    ['analyticsBefore', 'analyticsAfter', 'analyticsType'].forEach(id => section.querySelector('#' + id).addEventListener('change', update));
    update();
    return { snapshots: list.length };
  }
  global.CatalogAnalytics = Object.freeze({ compare, render, median, normaliseSnapshots, dateLabel });
})(typeof window !== 'undefined' ? window : globalThis);
