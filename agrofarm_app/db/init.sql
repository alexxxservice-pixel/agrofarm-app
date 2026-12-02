-- ============================================================================
-- База даних інформаційної системи управління фермою "AgroFarm"
-- Курсова робота з дисципліни "Організація баз даних та знань"
-- Виконав: Наумчук Олексій Володимирович, група ІПЗ-34
-- СУБД: PostgreSQL 16
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Користувачі системи (авторизація та ролі)
CREATE TABLE users (
    user_id       SERIAL PRIMARY KEY,
    username      VARCHAR(60)  NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    full_name     VARCHAR(120) NOT NULL,
    role          VARCHAR(30)  NOT NULL DEFAULT 'worker'
                  CONSTRAINT chk_users_role CHECK (role IN ('admin', 'agronomist', 'veterinarian', 'worker')),
    created_at    TIMESTAMP    NOT NULL DEFAULT NOW()
);

-- 2. Працівники ферми
CREATE TABLE workers (
    worker_id  SERIAL PRIMARY KEY,
    full_name  VARCHAR(120) NOT NULL,
    position   VARCHAR(80)  NOT NULL,
    phone      VARCHAR(25)  UNIQUE,
    hire_date  DATE         NOT NULL DEFAULT CURRENT_DATE,
    salary     NUMERIC(10, 2) NOT NULL CONSTRAINT chk_workers_salary CHECK (salary > 0),
    status     VARCHAR(20)  NOT NULL DEFAULT 'active'
               CONSTRAINT chk_workers_status CHECK (status IN ('active', 'vacation', 'dismissed'))
);

-- 3. Земельні ділянки / поля
CREATE TABLE fields (
    field_id              SERIAL PRIMARY KEY,
    name                  VARCHAR(100) NOT NULL UNIQUE,
    area_ha               NUMERIC(8, 2) NOT NULL CONSTRAINT chk_fields_area CHECK (area_ha > 0),
    soil_type             VARCHAR(60)  NOT NULL,
    status                VARCHAR(20)  NOT NULL DEFAULT 'cultivated'
                          CONSTRAINT chk_fields_status CHECK (status IN ('cultivated', 'fallow', 'harvested')),
    responsible_worker_id INTEGER REFERENCES workers(worker_id) ON DELETE SET NULL
);

-- 4. Сільськогосподарські культури
CREATE TABLE crops (
    crop_id                 SERIAL PRIMARY KEY,
    name                    VARCHAR(80)  NOT NULL UNIQUE,
    variety                 VARCHAR(80),
    growing_days            INTEGER      NOT NULL CONSTRAINT chk_crops_days CHECK (growing_days > 0),
    expected_yield_t_per_ha NUMERIC(6, 2) NOT NULL CONSTRAINT chk_crops_yield CHECK (expected_yield_t_per_ha > 0)
);

-- 5. Посіви та збір врожаю
CREATE TABLE plantings (
    planting_id           SERIAL PRIMARY KEY,
    field_id              INTEGER NOT NULL REFERENCES fields(field_id) ON DELETE CASCADE,
    crop_id               INTEGER NOT NULL REFERENCES crops(crop_id) ON DELETE RESTRICT,
    worker_id             INTEGER REFERENCES workers(worker_id) ON DELETE SET NULL,
    sowing_date           DATE    NOT NULL,
    expected_harvest_date DATE    NOT NULL,
    actual_harvest_date   DATE,
    harvested_tons        NUMERIC(10, 2) NOT NULL DEFAULT 0 CONSTRAINT chk_plantings_tons CHECK (harvested_tons >= 0),
    status                VARCHAR(20) NOT NULL DEFAULT 'growing'
                          CONSTRAINT chk_plantings_status CHECK (status IN ('growing', 'harvested', 'failed')),
    CONSTRAINT chk_plantings_dates CHECK (expected_harvest_date >= sowing_date)
);

-- 6. Облік тварин
CREATE TABLE animals (
    animal_id     SERIAL PRIMARY KEY,
    tag_number    VARCHAR(30)  NOT NULL UNIQUE,
    species       VARCHAR(50)  NOT NULL,
    breed         VARCHAR(80),
    birth_date    DATE,
    weight_kg     NUMERIC(7, 2) NOT NULL CONSTRAINT chk_animals_weight CHECK (weight_kg > 0),
    health_status VARCHAR(20)  NOT NULL DEFAULT 'healthy'
                  CONSTRAINT chk_animals_health CHECK (health_status IN ('healthy', 'sick', 'quarantine')),
    caretaker_id  INTEGER REFERENCES workers(worker_id) ON DELETE SET NULL
);

-- 7. Ветеринарні огляди та вакцинації
CREATE TABLE vet_records (
    record_id      SERIAL PRIMARY KEY,
    animal_id      INTEGER     NOT NULL REFERENCES animals(animal_id) ON DELETE CASCADE,
    vet_name       VARCHAR(120) NOT NULL,
    procedure_type VARCHAR(30) NOT NULL
                   CONSTRAINT chk_vet_proc CHECK (procedure_type IN ('vaccination', 'checkup', 'treatment')),
    record_date    DATE        NOT NULL DEFAULT CURRENT_DATE,
    next_due_date  DATE,
    notes          TEXT
);

-- 8. Склад кормів, добрив, насіння та палива
CREATE TABLE inventory (
    item_id       SERIAL PRIMARY KEY,
    name          VARCHAR(100) NOT NULL UNIQUE,
    category      VARCHAR(30)  NOT NULL
                  CONSTRAINT chk_inv_cat CHECK (category IN ('feed', 'fertilizer', 'seed', 'fuel', 'equipment')),
    quantity      NUMERIC(10, 2) NOT NULL DEFAULT 0 CONSTRAINT chk_inv_qty CHECK (quantity >= 0),
    unit          VARCHAR(20)  NOT NULL,
    min_threshold NUMERIC(10, 2) NOT NULL DEFAULT 0 CONSTRAINT chk_inv_min CHECK (min_threshold >= 0),
    updated_at    TIMESTAMP    NOT NULL DEFAULT NOW()
);

-- 9. Сільськогосподарська техніка
CREATE TABLE machinery (
    machine_id         SERIAL PRIMARY KEY,
    name               VARCHAR(100) NOT NULL,
    model              VARCHAR(80),
    plate_number       VARCHAR(25)  UNIQUE,
    status             VARCHAR(20)  NOT NULL DEFAULT 'operational'
                       CONSTRAINT chk_mach_status CHECK (status IN ('operational', 'maintenance', 'broken')),
    assigned_worker_id INTEGER REFERENCES workers(worker_id) ON DELETE SET NULL
);

-- 10. Фінансові операції (доходи та витрати)
CREATE TABLE transactions (
    tx_id              SERIAL PRIMARY KEY,
    tx_type            VARCHAR(15) NOT NULL CONSTRAINT chk_tx_type CHECK (tx_type IN ('income', 'expense')),
    category           VARCHAR(60) NOT NULL,
    amount             NUMERIC(12, 2) NOT NULL CONSTRAINT chk_tx_amount CHECK (amount > 0),
    tx_date            DATE        NOT NULL DEFAULT CURRENT_DATE,
    description        TEXT,
    created_by_user_id INTEGER REFERENCES users(user_id) ON DELETE SET NULL
);

-- Індекси для оптимізації інформаційно-пошукових запитів
CREATE INDEX idx_plantings_field ON plantings(field_id);
CREATE INDEX idx_plantings_status ON plantings(status);
CREATE INDEX idx_animals_species ON animals(species);
CREATE INDEX idx_animals_health ON animals(health_status);
CREATE INDEX idx_vet_records_animal ON vet_records(animal_id);
CREATE INDEX idx_transactions_date ON transactions(tx_date);
CREATE INDEX idx_transactions_type ON transactions(tx_type);

-- Представлення (VIEW) для аналітики
CREATE OR REPLACE VIEW v_farm_finance_summary AS
SELECT
    tx_type,
    category,
    COUNT(*) AS operations_count,
    SUM(amount) AS total_amount
FROM transactions
GROUP BY tx_type, category;

CREATE OR REPLACE VIEW v_low_stock_inventory AS
SELECT
    item_id,
    name,
    category,
    quantity,
    min_threshold,
    unit,
    (min_threshold - quantity) AS deficit
FROM inventory
WHERE quantity <= min_threshold;

-- ============================================================================
-- Початкове наповнення тестовими даними (Seed Data)
-- ============================================================================

-- Демо-користувач (логін: admin, пароль: admin123)
INSERT INTO users (username, password_hash, full_name, role)
VALUES
    ('admin', crypt('admin123', gen_salt('bf')), 'Наумчук Олексій Володимирович', 'admin'),
    ('agronom', crypt('agronom123', gen_salt('bf')), 'Коваленко Іван Петрович', 'agronomist'),
    ('vet', crypt('vet123', gen_salt('bf')), 'Мельник Олена Сергіївна', 'veterinarian');

INSERT INTO workers (full_name, position, phone, hire_date, salary, status)
VALUES
    ('Коваленко Іван Петрович', 'Головний агроном', '+380671112233', '2022-03-15', 28000.00, 'active'),
    ('Мельник Олена Сергіївна', 'Ветеринарний лікар', '+380672223344', '2023-01-10', 26500.00, 'active'),
    ('Бондаренко Тарас Олегович', 'Тракторист-механізатор', '+380673334455', '2021-05-20', 22000.00, 'active'),
    ('Шевченко Марія Василівна', 'Оператор тваринництва', '+380674445566', '2023-06-01', 19500.00, 'active'),
    ('Ткаченко Дмитро Андрійович', 'Комірник', '+380675556677', '2024-02-12', 18000.00, 'vacation');

INSERT INTO fields (name, area_ha, soil_type, status, responsible_worker_id)
VALUES
    ('Поле №1 (Північне)', 45.50, 'Чорнозем типовий', 'cultivated', 1),
    ('Поле №2 (Центральне)', 62.00, 'Чорнозем опідзолений', 'cultivated', 1),
    ('Поле №3 (Західне)', 38.20, 'Сірий лісовий ґрунт', 'harvested', 3),
    ('Поле №4 (Південне)', 25.00, 'Лучно-чорноземний', 'fallow', 1);

INSERT INTO crops (name, variety, growing_days, expected_yield_t_per_ha)
VALUES
    ('Пшениця озима', 'Подолянка', 270, 6.20),
    ('Кукурудза', 'ДКС 4014', 135, 9.50),
    ('Соняшник', 'НК Неома', 115, 3.40),
    ('Ячмінь ярий', 'Водограй', 95, 4.80),
    ('Соя', 'Аполло', 120, 3.10),
    ('Ріпак озимий', 'Шерпа', 280, 3.90);

INSERT INTO plantings (field_id, crop_id, worker_id, sowing_date, expected_harvest_date, actual_harvest_date, harvested_tons, status)
VALUES
    (1, 2, 1, '2026-04-20', '2026-09-05', '2026-09-08', 418.50, 'harvested'),
    (2, 1, 1, '2026-09-25', '2027-07-01', NULL, 0.00, 'growing'),
    (3, 3, 3, '2026-04-15', '2026-08-10', '2026-08-12', 124.80, 'harvested'),
    (4, 4, 1, '2026-03-28', '2026-07-10', '2026-07-12', 115.00, 'harvested'),
    (1, 6, 1, '2026-09-10', '2027-06-25', NULL, 0.00, 'growing'),
    (3, 5, 3, '2026-05-02', '2026-09-18', '2026-09-20', 112.40, 'harvested');

INSERT INTO animals (tag_number, species, breed, birth_date, weight_kg, health_status, caretaker_id)
VALUES
    ('UA-001', 'ВРХ (Корова)', 'Голштинська', '2022-04-12', 580.00, 'healthy', 4),
    ('UA-002', 'ВРХ (Корова)', 'Симентальська', '2023-02-19', 515.50, 'healthy', 4),
    ('UA-003', 'ВРХ (Бик)', 'Абердин-ангус', '2024-01-08', 640.00, 'quarantine', 4),
    ('UA-004', 'Свиня', 'Ландрас', '2025-05-14', 118.00, 'healthy', 4),
    ('UA-005', 'Вівця', 'Меринос', '2024-08-22', 68.50, 'sick', 4),
    ('UA-006', 'ВРХ (Корова)', 'Українська чорно-ряба', '2021-11-03', 595.00, 'healthy', 4),
    ('UA-007', 'Свиня', 'Велика біла', '2025-03-10', 132.00, 'healthy', 4),
    ('UA-008', 'Коза', 'Зааненська', '2024-04-18', 54.00, 'healthy', 4);

INSERT INTO vet_records (animal_id, vet_name, procedure_type, record_date, next_due_date, notes)
VALUES
    (1, 'Мельник Олена Сергіївна', 'vaccination', '2026-10-10', '2027-04-10', 'Планова вакцинація проти сибірки'),
    (2, 'Мельник Олена Сергіївна', 'checkup', '2026-11-05', '2027-02-05', 'Загальний огляд, показники в нормі'),
    (3, 'Мельник Олена Сергіївна', 'treatment', '2026-11-20', '2026-12-05', 'Тимчасовий карантин, курс вітамінів'),
    (5, 'Мельник Олена Сергіївна', 'treatment', '2026-11-28', '2026-12-03', 'Лікування застуди, повторний огляд'),
    (6, 'Мельник Олена Сергіївна', 'vaccination', '2026-11-12', '2027-05-12', 'Комплексна профілактична вакцинація'),
    (7, 'Мельник Олена Сергіївна', 'checkup', '2026-11-25', '2027-02-25', 'Плановий огляд поголів’я');

INSERT INTO inventory (name, category, quantity, unit, min_threshold)
VALUES
    ('Комбікорм для ВРХ', 'feed', 2400.00, 'кг', 500.00),
    ('Селітра аміачна', 'fertilizer', 420.00, 'кг', 600.00),
    ('Насіння кукурудзи ДКС', 'seed', 350.00, 'кг', 200.00),
    ('Дизельне паливо', 'fuel', 1800.00, 'л', 1000.00),
    ('Сіно лугове', 'feed', 450.00, 'кг', 800.00),
    ('Карбамід (сечовина)', 'fertilizer', 1250.00, 'кг', 400.00),
    ('Насіння пшениці Подолянка', 'seed', 900.00, 'кг', 300.00),
    ('Мастило моторне 15W-40', 'fuel', 140.00, 'л', 150.00);

INSERT INTO machinery (name, model, plate_number, status, assigned_worker_id)
VALUES
    ('Трактор John Deere', '6155M', 'AA 4512 BH', 'operational', 3),
    ('Комбайн Claas', 'Tucano 450', 'AA 7781 BH', 'operational', 3),
    ('Сівалка Horsch', 'Pronto 6 DC', 'AA 1094 BH', 'maintenance', 1),
    ('Обприскувач Amazone', 'UX 4200', 'AA 3319 BH', 'operational', 3);

INSERT INTO transactions (tx_type, category, amount, tx_date, description, created_by_user_id)
VALUES
    ('income', 'Продаж врожаю', 1850000.00, '2026-09-15', 'Реалізація кукурудзи (418.5 т)', 1),
    ('income', 'Продаж соняшнику', 1420000.00, '2026-08-25', 'Реалізація врожаю з Поля №3', 1),
    ('income', 'Продаж сої', 980000.00, '2026-09-28', 'Реалізація сої (112.4 т)', 1),
    ('income', 'Молочна продукція', 315000.00, '2026-11-18', 'Поставка молока на молокозавод', 1),
    ('expense', 'Закупівля добрив', 195000.00, '2026-04-02', 'Аміачна селітра та КАС', 2),
    ('expense', 'Паливо та мастила', 148000.00, '2026-08-01', 'Дизель для збиральної кампанії', 1),
    ('expense', 'Ветеринарія та корми', 64000.00, '2026-11-10', 'Комбікорми та вакцини', 3),
    ('expense', 'Ремонт техніки', 42500.00, '2026-11-22', 'ТО сівалки Horsch Pronto 6 DC', 1);
