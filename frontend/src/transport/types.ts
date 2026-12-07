export type ClientTrustLevel = 'local_trusted' | 'remote_restricted';

export interface TransportCapabilities {
  local_os_dialogs: boolean;
  embedded_browser: boolean;
  screen_snip: boolean;
  desktop_pet: boolean;
  http_upload: boolean;
}

export interface HelloPayload {
  boot_id?: string;
  trust?: ClientTrustLevel;
  client_kind?: string;
  protocol_version?: number;
  capabilities?: Partial<TransportCapabilities>;
}

export interface RpcOptions {
  timeoutMs?: number;
}

export type HostWindowMethod =
  | 'window_minimize'
  | 'window_toggle_maximize'
  | 'window_native_maximize'
  | 'window_close'
  | 'window_confirm_close'
  | 'window_is_maximized'
  | 'window_begin_drag'
  | 'window_begin_resize'
  | 'set_titlebar_theme';
