-- ============================================================================
-- Інформаційно-пошукові запити (розділ 4.3.2 курсової роботи)
-- Тема: "База даних та інформаційна система управління фермою"
-- ============================================================================

-- 1. Загальна врожайність та ефективність кожного поля (JOIN + обчислення)
SELECT
    f.name AS field_name,
    f.area_ha,
    c.name AS crop_name,
    p.sowing_date,
    p.harvested_tons,
    ROUND(p.harvested_tons / NULLIF(f.area_ha, 0), 2) AS actual_t_per_ha,
    c.expected_yield_t_per_ha,
    w.full_name AS responsible_worker
FROM plantings p
JOIN fields f ON f.field_id = p.field_id
JOIN crops c ON c.crop_id = p.crop_id
LEFT JOIN workers w ON w.worker_id = p.worker_id
ORDER BY p.sowing_date DESC;

-- 2. Топ культур за зібраним врожаєм (GROUP BY + HAVING + агрегація)
SELECT
    c.name AS crop_name,
    COUNT(p.planting_id) AS plantings_count,
    SUM(f.area_ha) AS total_area_ha,
    SUM(p.harvested_tons) AS total_harvest_tons
FROM crops c
JOIN plantings p ON p.crop_id = c.crop_id
JOIN fields f ON f.field_id = p.field_id
WHERE p.status = 'harvested'
GROUP BY c.crop_id, c.name
HAVING SUM(p.harvested_tons) > 0
ORDER BY total_harvest_tons DESC;

-- 3. Тварини, які потребують уваги або прострочили/мають найближчий ветогляд
SELECT
    a.tag_number,
    a.species,
    a.breed,
    a.health_status,
    v.procedure_type,
    v.next_due_date,
    v.vet_name,
    w.full_name AS caretaker
FROM animals a
LEFT JOIN vet_records v ON v.animal_id = a.animal_id
LEFT JOIN workers w ON w.worker_id = a.caretaker_id
WHERE a.health_status <> 'healthy'
   OR (v.next_due_date IS NOT NULL AND v.next_due_date <= CURRENT_DATE + INTERVAL '14 days')
ORDER BY v.next_due_date ASC NULLS LAST;

-- 4. Критичні залишки на складі (використання VIEW v_low_stock_inventory)
SELECT
    item_id,
    name,
    category,
    quantity,
    min_threshold,
    unit,
    deficit
FROM v_low_stock_inventory
ORDER BY deficit DESC;

-- 5. Фінансовий баланс ферми: доходи, витрати та чистий прибуток
SELECT
    SUM(CASE WHEN tx_type = 'income' THEN amount ELSE 0 END) AS total_income,
    SUM(CASE WHEN tx_type = 'expense' THEN amount ELSE 0 END) AS total_expense,
    SUM(CASE WHEN tx_type = 'income' THEN amount ELSE -amount END) AS net_profit
FROM transactions;

-- 6. Навантаження на працівників (поля, тварини, техніка) через CTE та підзапити
WITH stats AS (
    SELECT
        w.worker_id,
        w.full_name,
        w.position,
        (SELECT COUNT(*) FROM fields f WHERE f.responsible_worker_id = w.worker_id) AS fields_count,
        (SELECT COUNT(*) FROM animals a WHERE a.caretaker_id = w.worker_id) AS animals_count,
        (SELECT COUNT(*) FROM machinery m WHERE m.assigned_worker_id = w.worker_id) AS machinery_count
    FROM workers w
    WHERE w.status = 'active'
)
SELECT * FROM stats
ORDER BY (fields_count + animals_count + machinery_count) DESC;
