BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 0001

CREATE TABLE account_groups (
    id SERIAL NOT NULL, 
    name VARCHAR(128) NOT NULL, 
    description TEXT, 
    PRIMARY KEY (id), 
    UNIQUE (name)
);

CREATE TABLE mt5_accounts (
    id SERIAL NOT NULL, 
    display_name VARCHAR(128) NOT NULL, 
    login BIGINT NOT NULL, 
    password_enc TEXT NOT NULL, 
    broker_name VARCHAR(128) NOT NULL, 
    server VARCHAR(128) NOT NULL, 
    currency VARCHAR(8) NOT NULL, 
    account_type VARCHAR(32) NOT NULL, 
    is_live BOOLEAN NOT NULL, 
    category VARCHAR(16) NOT NULL, 
    terminal_path VARCHAR(512), 
    connector VARCHAR(16) NOT NULL, 
    worker_url VARCHAR(512), 
    worker_secret_enc TEXT, 
    default_lot NUMERIC(14, 4) NOT NULL, 
    lot_multiplier NUMERIC(14, 4) NOT NULL, 
    max_lot NUMERIC(14, 4), 
    trading_enabled BOOLEAN NOT NULL, 
    hedging_terms_acknowledged BOOLEAN NOT NULL, 
    notes TEXT, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    removed_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    CONSTRAINT uq_account_login_server UNIQUE (login, server)
);

CREATE TABLE risk_settings (
    id SERIAL NOT NULL, 
    max_lot_per_account NUMERIC(14, 4) NOT NULL, 
    max_combined_lot NUMERIC(14, 4) NOT NULL, 
    max_net_exposure_lots NUMERIC(14, 4) NOT NULL, 
    max_open_positions INTEGER NOT NULL, 
    max_daily_trades INTEGER NOT NULL, 
    max_spread_points INTEGER NOT NULL, 
    max_slippage_points INTEGER NOT NULL, 
    min_free_margin NUMERIC(20, 8) NOT NULL, 
    min_margin_level_pct NUMERIC(20, 8) NOT NULL, 
    max_execution_delay_ms INTEGER NOT NULL, 
    max_daily_loss NUMERIC(20, 8) NOT NULL, 
    daily_profit_target NUMERIC(20, 8), 
    hourly_max_loss NUMERIC(20, 8), 
    hourly_profit_target NUMERIC(20, 8), 
    max_floating_loss NUMERIC(20, 8) NOT NULL, 
    min_equity NUMERIC(20, 8) NOT NULL, 
    trading_session_start VARCHAR(5), 
    trading_session_end VARCHAR(5), 
    default_unmatched_policy VARCHAR(32) NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id)
);

CREATE TABLE roles (
    id SERIAL NOT NULL, 
    name VARCHAR(32) NOT NULL, 
    description VARCHAR(255), 
    PRIMARY KEY (id), 
    UNIQUE (name)
);

CREATE TABLE account_balance_snapshots (
    id SERIAL NOT NULL, 
    account_id INTEGER NOT NULL, 
    balance NUMERIC(20, 8) NOT NULL, 
    credit NUMERIC(20, 8) NOT NULL, 
    ts TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id) ON DELETE CASCADE
);

CREATE INDEX ix_account_balance_snapshots_account_id ON account_balance_snapshots (account_id);

CREATE INDEX ix_account_balance_snapshots_ts ON account_balance_snapshots (ts);

CREATE TABLE account_group_members (
    id SERIAL NOT NULL, 
    group_id INTEGER NOT NULL, 
    account_id INTEGER NOT NULL, 
    leg_label VARCHAR(8) NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id) ON DELETE CASCADE, 
    FOREIGN KEY(group_id) REFERENCES account_groups (id) ON DELETE CASCADE, 
    UNIQUE (group_id, account_id)
);

CREATE TABLE equity_snapshots (
    id SERIAL NOT NULL, 
    account_id INTEGER, 
    equity NUMERIC(20, 8) NOT NULL, 
    floating NUMERIC(20, 8) NOT NULL, 
    ts TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id) ON DELETE CASCADE
);

CREATE INDEX ix_equity_snapshots_account_id ON equity_snapshots (account_id);

CREATE INDEX ix_equity_snapshots_ts ON equity_snapshots (ts);

CREATE TABLE symbol_mappings (
    id SERIAL NOT NULL, 
    instrument VARCHAR(32) NOT NULL, 
    account_id INTEGER NOT NULL, 
    broker_symbol VARCHAR(64) NOT NULL, 
    validated BOOLEAN NOT NULL, 
    validated_at TIMESTAMP WITH TIME ZONE, 
    contract_size NUMERIC(24, 10), 
    spec_snapshot JSON, 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id) ON DELETE CASCADE, 
    CONSTRAINT uq_symbol_map UNIQUE (account_id, instrument)
);

CREATE INDEX ix_symbol_mappings_instrument ON symbol_mappings (instrument);

CREATE TABLE users (
    id SERIAL NOT NULL, 
    email VARCHAR(255) NOT NULL, 
    full_name VARCHAR(128) NOT NULL, 
    password_hash VARCHAR(255) NOT NULL, 
    role_id INTEGER NOT NULL, 
    is_active BOOLEAN NOT NULL, 
    totp_secret_enc TEXT, 
    totp_enabled BOOLEAN NOT NULL, 
    timezone VARCHAR(64) NOT NULL, 
    failed_logins INTEGER NOT NULL, 
    locked_until TIMESTAMP WITH TIME ZONE, 
    last_login_at TIMESTAMP WITH TIME ZONE, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(role_id) REFERENCES roles (id)
);

CREATE UNIQUE INDEX ix_users_email ON users (email);

CREATE TABLE worker_health_status (
    account_id INTEGER NOT NULL, 
    status VARCHAR(16) NOT NULL, 
    terminal_connected BOOLEAN NOT NULL, 
    last_heartbeat_at TIMESTAMP WITH TIME ZONE, 
    latency_ms NUMERIC(12, 3), 
    details JSON, 
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (account_id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id) ON DELETE CASCADE
);

CREATE TABLE application_settings (
    key VARCHAR(64) NOT NULL, 
    value JSON, 
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    updated_by INTEGER, 
    PRIMARY KEY (key), 
    FOREIGN KEY(updated_by) REFERENCES users (id) ON DELETE SET NULL
);

CREATE TABLE audit_logs (
    id SERIAL NOT NULL, 
    user_id INTEGER, 
    action VARCHAR(64) NOT NULL, 
    entity VARCHAR(64), 
    entity_id VARCHAR(64), 
    ip VARCHAR(64), 
    data JSON, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE INDEX ix_audit_logs_action ON audit_logs (action);

CREATE INDEX ix_audit_logs_created_at ON audit_logs (created_at);

CREATE INDEX ix_audit_logs_user_id ON audit_logs (user_id);

CREATE TABLE login_history (
    id SERIAL NOT NULL, 
    user_id INTEGER, 
    email VARCHAR(255) NOT NULL, 
    ip VARCHAR(64), 
    user_agent VARCHAR(512), 
    success BOOLEAN NOT NULL, 
    reason VARCHAR(128), 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE INDEX ix_login_history_created_at ON login_history (created_at);

CREATE INDEX ix_login_history_user_id ON login_history (user_id);

CREATE TABLE notifications (
    id SERIAL NOT NULL, 
    user_id INTEGER, 
    type VARCHAR(64) NOT NULL, 
    severity VARCHAR(16) NOT NULL, 
    title VARCHAR(255) NOT NULL, 
    body TEXT NOT NULL, 
    channels JSON, 
    delivery JSON, 
    read_at TIMESTAMP WITH TIME ZONE, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_notifications_created_at ON notifications (created_at);

CREATE INDEX ix_notifications_user_id ON notifications (user_id);

CREATE TABLE password_reset_tokens (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    token_hash VARCHAR(128) NOT NULL, 
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    used_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    UNIQUE (token_hash)
);

CREATE TABLE trade_groups (
    id SERIAL NOT NULL, 
    group_code VARCHAR(32) NOT NULL, 
    mode VARCHAR(32) NOT NULL, 
    instrument VARCHAR(32) NOT NULL, 
    status VARCHAR(32) NOT NULL, 
    status_reason TEXT, 
    is_live BOOLEAN NOT NULL, 
    created_by INTEGER, 
    combined_target NUMERIC(20, 8), 
    combined_max_loss NUMERIC(20, 8), 
    close_remaining_leg BOOLEAN NOT NULL, 
    unmatched_policy VARCHAR(32) NOT NULL, 
    exec_time_diff_ms NUMERIC(12, 3), 
    floating_pnl NUMERIC(20, 8), 
    max_floating_profit NUMERIC(20, 8), 
    max_floating_loss NUMERIC(20, 8), 
    realized_pnl NUMERIC(20, 8), 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    opened_at TIMESTAMP WITH TIME ZONE, 
    closed_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(created_by) REFERENCES users (id) ON DELETE SET NULL
);

CREATE INDEX ix_trade_groups_created_at ON trade_groups (created_at);

CREATE UNIQUE INDEX ix_trade_groups_group_code ON trade_groups (group_code);

CREATE INDEX ix_trade_groups_status ON trade_groups (status);

CREATE TABLE trading_templates (
    id SERIAL NOT NULL, 
    name VARCHAR(128) NOT NULL, 
    symbol VARCHAR(32) NOT NULL, 
    mode VARCHAR(32) NOT NULL, 
    tp_mode VARCHAR(16), 
    tp_value NUMERIC(24, 10), 
    sl_mode VARCHAR(16), 
    sl_value NUMERIC(24, 10), 
    combined_target NUMERIC(20, 8), 
    combined_max_loss NUMERIC(20, 8), 
    max_spread_points INTEGER, 
    max_exec_delay_ms INTEGER, 
    close_remaining_leg BOOLEAN NOT NULL, 
    created_by INTEGER, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(created_by) REFERENCES users (id) ON DELETE SET NULL, 
    UNIQUE (name)
);

CREATE TABLE user_permissions (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    permission VARCHAR(64) NOT NULL, 
    granted BOOLEAN NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    UNIQUE (user_id, permission)
);

CREATE INDEX ix_user_permissions_user_id ON user_permissions (user_id);

CREATE TABLE user_sessions (
    id VARCHAR(64) NOT NULL, 
    user_id INTEGER NOT NULL, 
    ip VARCHAR(64), 
    user_agent VARCHAR(512), 
    mfa_passed BOOLEAN NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    last_seen_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    revoked_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_user_sessions_user_id ON user_sessions (user_id);

CREATE TABLE execution_logs (
    id SERIAL NOT NULL, 
    trade_group_id INTEGER, 
    account_id INTEGER, 
    level VARCHAR(16) NOT NULL, 
    event VARCHAR(64) NOT NULL, 
    message TEXT NOT NULL, 
    data JSON, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id) ON DELETE SET NULL, 
    FOREIGN KEY(trade_group_id) REFERENCES trade_groups (id) ON DELETE CASCADE
);

CREATE INDEX ix_execution_logs_created_at ON execution_logs (created_at);

CREATE INDEX ix_execution_logs_trade_group_id ON execution_logs (trade_group_id);

CREATE TABLE risk_events (
    id SERIAL NOT NULL, 
    type VARCHAR(64) NOT NULL, 
    severity VARCHAR(16) NOT NULL, 
    account_id INTEGER, 
    trade_group_id INTEGER, 
    message TEXT NOT NULL, 
    data JSON, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    resolved_at TIMESTAMP WITH TIME ZONE, 
    resolved_by INTEGER, 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id) ON DELETE SET NULL, 
    FOREIGN KEY(resolved_by) REFERENCES users (id) ON DELETE SET NULL, 
    FOREIGN KEY(trade_group_id) REFERENCES trade_groups (id) ON DELETE SET NULL
);

CREATE INDEX ix_risk_events_created_at ON risk_events (created_at);

CREATE INDEX ix_risk_events_type ON risk_events (type);

CREATE TABLE trade_deals (
    id SERIAL NOT NULL, 
    account_id INTEGER NOT NULL, 
    trade_group_id INTEGER, 
    deal_ticket BIGINT NOT NULL, 
    order_ticket BIGINT, 
    position_ticket BIGINT, 
    symbol VARCHAR(64) NOT NULL, 
    side VARCHAR(4) NOT NULL, 
    entry VARCHAR(8) NOT NULL, 
    volume NUMERIC(14, 4) NOT NULL, 
    price NUMERIC(24, 10) NOT NULL, 
    profit NUMERIC(20, 8) NOT NULL, 
    commission NUMERIC(20, 8) NOT NULL, 
    swap NUMERIC(20, 8) NOT NULL, 
    fee NUMERIC(20, 8) NOT NULL, 
    comment VARCHAR(64), 
    time TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id), 
    FOREIGN KEY(trade_group_id) REFERENCES trade_groups (id) ON DELETE SET NULL, 
    CONSTRAINT uq_deal UNIQUE (account_id, deal_ticket)
);

CREATE INDEX ix_trade_deals_account_id ON trade_deals (account_id);

CREATE INDEX ix_trade_deals_time ON trade_deals (time);

CREATE INDEX ix_trade_deals_trade_group_id ON trade_deals (trade_group_id);

CREATE TABLE trade_orders (
    id SERIAL NOT NULL, 
    trade_group_id INTEGER NOT NULL, 
    account_id INTEGER NOT NULL, 
    leg_label VARCHAR(8) NOT NULL, 
    purpose VARCHAR(16) NOT NULL, 
    tag VARCHAR(31) NOT NULL, 
    broker_symbol VARCHAR(64) NOT NULL, 
    side VARCHAR(4) NOT NULL, 
    requested_volume NUMERIC(14, 4) NOT NULL, 
    filled_volume NUMERIC(14, 4) NOT NULL, 
    requested_price NUMERIC(24, 10), 
    executed_price NUMERIC(24, 10), 
    sl NUMERIC(24, 10), 
    tp NUMERIC(24, 10), 
    order_ticket BIGINT, 
    deal_ticket BIGINT, 
    position_ticket BIGINT, 
    request_ts TIMESTAMP WITH TIME ZONE, 
    response_ts TIMESTAMP WITH TIME ZONE, 
    latency_ms NUMERIC(12, 3), 
    slippage_points NUMERIC(24, 10), 
    retcode INTEGER, 
    broker_comment VARCHAR(255), 
    status VARCHAR(24) NOT NULL, 
    protection_verified BOOLEAN NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id), 
    FOREIGN KEY(trade_group_id) REFERENCES trade_groups (id) ON DELETE CASCADE
);

CREATE INDEX ix_trade_orders_account_id ON trade_orders (account_id);

CREATE INDEX ix_trade_orders_position_ticket ON trade_orders (position_ticket);

CREATE INDEX ix_trade_orders_tag ON trade_orders (tag);

CREATE INDEX ix_trade_orders_trade_group_id ON trade_orders (trade_group_id);

CREATE TABLE trade_positions (
    id SERIAL NOT NULL, 
    account_id INTEGER NOT NULL, 
    trade_group_id INTEGER, 
    leg_label VARCHAR(8), 
    position_ticket BIGINT NOT NULL, 
    symbol VARCHAR(64) NOT NULL, 
    side VARCHAR(4) NOT NULL, 
    volume NUMERIC(14, 4) NOT NULL, 
    open_price NUMERIC(24, 10) NOT NULL, 
    sl NUMERIC(24, 10), 
    tp NUMERIC(24, 10), 
    managed BOOLEAN NOT NULL, 
    status VARCHAR(16) NOT NULL, 
    opened_at TIMESTAMP WITH TIME ZONE, 
    closed_at TIMESTAMP WITH TIME ZONE, 
    realized_pnl NUMERIC(20, 8), 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id), 
    FOREIGN KEY(trade_group_id) REFERENCES trade_groups (id) ON DELETE SET NULL, 
    CONSTRAINT uq_position UNIQUE (account_id, position_ticket)
);

CREATE INDEX ix_trade_positions_account_id ON trade_positions (account_id);

CREATE INDEX ix_trade_positions_trade_group_id ON trade_positions (trade_group_id);

CREATE TABLE trade_requests (
    id SERIAL NOT NULL, 
    idempotency_key VARCHAR(128) NOT NULL, 
    user_id INTEGER, 
    payload JSON NOT NULL, 
    payload_hash VARCHAR(64) NOT NULL, 
    trade_group_id INTEGER, 
    status VARCHAR(32) NOT NULL, 
    error TEXT, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(trade_group_id) REFERENCES trade_groups (id) ON DELETE SET NULL, 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE SET NULL, 
    UNIQUE (idempotency_key)
);

CREATE INDEX ix_trade_requests_created_at ON trade_requests (created_at);

CREATE INDEX ix_trade_requests_payload_hash ON trade_requests (payload_hash);

CREATE TABLE trading_template_accounts (
    id SERIAL NOT NULL, 
    template_id INTEGER NOT NULL, 
    account_id INTEGER, 
    leg_label VARCHAR(8) NOT NULL, 
    side VARCHAR(4) NOT NULL, 
    lot NUMERIC(14, 4) NOT NULL, 
    tp_mode VARCHAR(16), 
    tp_value NUMERIC(24, 10), 
    sl_mode VARCHAR(16), 
    sl_value NUMERIC(24, 10), 
    priority INTEGER NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(account_id) REFERENCES mt5_accounts (id) ON DELETE SET NULL, 
    FOREIGN KEY(template_id) REFERENCES trading_templates (id) ON DELETE CASCADE
);

INSERT INTO alembic_version (version_num) VALUES ('0001') RETURNING alembic_version.version_num;

COMMIT;

