-- Used by seed_demo.py. The transaction-local settings contain bcrypt hashes.
DO $seed$
DECLARE
    workspace_id integer;
    viewer_id integer;
    owner_id integer;
    analyst_id integer;
    northstar_id integer;
    atlas_id integer;
    assigned_order_id integer;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('clientflow:public-demo-seed'));
    IF EXISTS (SELECT 1 FROM organizations) OR EXISTS (SELECT 1 FROM users) THEN
        RAISE EXCEPTION 'Public demo seeding requires an empty ClientFlow database';
    END IF;

    INSERT INTO organizations (name) VALUES ('ClientFlow Demo') RETURNING id INTO workspace_id;

    INSERT INTO users
        (name, email, role, organization_id, password_hash, email_verified_at, organization_joined_at, notify_email)
    VALUES
        ('Демо-пользователь', 'demo@example.com', 'Employee', workspace_id,
         current_setting('clientflow.demo_password_hash'), NOW(), NOW(), false)
    RETURNING id INTO viewer_id;

    INSERT INTO users
        (name, email, role, organization_id, password_hash, email_verified_at, organization_joined_at, notify_email)
    VALUES
        ('Анна Орлова', 'demo-owner@example.com', 'Owner', workspace_id,
         current_setting('clientflow.demo_staff_hash'), NOW(), NOW(), false)
    RETURNING id INTO owner_id;

    INSERT INTO users
        (name, email, role, organization_id, password_hash, email_verified_at, organization_joined_at, notify_email)
    VALUES
        ('Михаил Волков', 'demo-analyst@example.com', 'Employee', workspace_id,
         current_setting('clientflow.demo_staff_hash'), NOW(), NOW(), false)
    RETURNING id INTO analyst_id;

    INSERT INTO client_companies (name, organization_id, contact_name, email, notes)
    VALUES ('Северстарт', workspace_id, 'Мария Смирнова', 'northstar@example.com',
            'Команда запускает кабинет для корпоративных клиентов.')
    RETURNING id INTO northstar_id;

    INSERT INTO client_companies (name, organization_id, contact_name, email, notes)
    VALUES ('Атлас Студия', workspace_id, 'Павел Лебедев', 'atlas@example.com',
            'Связь по проектам через ответственного менеджера.')
    RETURNING id INTO atlas_id;

    INSERT INTO orders (client_company_id, title, description, status, assignee_id, due_date, created_at)
    VALUES (northstar_id, 'Подготовить запуск клиентского кабинета',
            'Согласовать сценарии входа и опубликовать памятку для клиентской команды.',
            'In Progress', viewer_id, CURRENT_DATE + 5, NOW() - INTERVAL '1 day')
    RETURNING id INTO assigned_order_id;

    INSERT INTO orders
        (client_company_id, title, description, status, assignee_id, due_date, created_at, is_archived)
    VALUES
        (atlas_id, 'Обновить отчёт по сопровождению', 'Проверить обращения за последний месяц.',
         'New', analyst_id, CURRENT_DATE - 2, NOW() - INTERVAL '3 days', false),
        (northstar_id, 'Согласовать план внедрения', 'Зафиксировать этапы и подтвердить сроки с клиентом.',
         'Completed', owner_id, CURRENT_DATE - 3, NOW() - INTERVAL '10 days', false),
        (atlas_id, 'Провести вводную встречу', 'Итоги встречи переданы команде.',
         'Completed', owner_id, CURRENT_DATE - 14, NOW() - INTERVAL '21 days', true);

    INSERT INTO notifications (user_id, organization_id, order_id, type, title, body)
    VALUES (viewer_id, workspace_id, assigned_order_id, 'order_assigned',
            'Назначен новый заказ', 'Вам назначен заказ «Подготовить запуск клиентского кабинета».');
END
$seed$;
