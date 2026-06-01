# AgroFlow AI — Frontend Context (para desarrollo del backend)

> Documento autocontenido cuyo único propósito es darle al desarrollador
> del backend **todo lo que la app móvil ya espera**: contratos de datos,
> shapes de entidades, endpoints implicados, ciclos de vida, modelo de
> auth, flujos de pantalla y reglas de negocio que hoy viven en cliente
> y deberían migrar al servidor.
>
> Se asume lectura previa (o en paralelo) de:
> - `backend-blueprint.md` — diseño del backend ya planteado.
> - `deep-research-report.md` — investigación de fondo del producto.
>
> Cuando este documento contradiga al blueprint, **gana el blueprint** y
> hay que registrar la desviación en la sección [Discrepancias y deuda
> de alineación](#discrepancias-y-deuda-de-alineacion).
>
> Convención de nombres importante: en la UI se habla de **Finca** y
> **Parcela**. En el código del frontend la entidad de Parcela se llama
> `Zone` (legado). En el backend blueprint los nombres son `fields`
> (fincas) y `zones` (zonas/parcelas). Mapeo:
>
> | UI (español) | Frontend (código) | Backend blueprint |
> |---|---|---|
> | Finca | `Farm` | `field` |
> | Parcela | `Zone` | `zone` |
> | Nodo físico | `Device` | `device` |
> | Plantilla de nodo | `DeviceTemplate` | (no existe aún) |

---

## Tabla de contenido

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Stack y entorno de la app](#2-stack-y-entorno-de-la-app)
3. [Arquitectura del frontend](#3-arquitectura-del-frontend)
4. [Mapa de pantallas (expo-router)](#4-mapa-de-pantallas-expo-router)
5. [Modelo de dominio y tipos TypeScript](#5-modelo-de-dominio-y-tipos-typescript)
6. [Stores (Zustand) y ciclo de hidratación](#6-stores-zustand-y-ciclo-de-hidratacion)
7. [Auth y sesión](#7-auth-y-sesion)
8. [Capa de transporte esperada (HTTP + Realtime + Streams)](#8-capa-de-transporte-esperada-http--realtime--streams)
9. [Endpoints que el frontend espera del backend](#9-endpoints-que-el-frontend-espera-del-backend)
10. [Realtime / push (sensores, alertas, comandos)](#10-realtime--push-sensores-alertas-comandos)
11. [Reglas y motor de alertas (hoy en cliente)](#11-reglas-y-motor-de-alertas-hoy-en-cliente)
12. [Riego: contrato de comandos y estados](#12-riego-contrato-de-comandos-y-estados)
13. [Cámaras y streaming](#13-camaras-y-streaming)
14. [Devices y plantillas (provisioning)](#14-devices-y-plantillas-provisioning)
15. [Dashboard: view-model y agregados](#15-dashboard-view-model-y-agregados)
16. [Preferencias de usuario](#16-preferencias-de-usuario)
17. [Errores, offline y reintentos](#17-errores-offline-y-reintentos)
18. [Mocks y modo demo](#18-mocks-y-modo-demo)
19. [Discrepancias y deuda de alineación](#19-discrepancias-y-deuda-de-alineacion)
20. [Checklist mínimo del backend para desbloquear la app](#20-checklist-minimo-del-backend-para-desbloquear-la-app)

---

## 1. Resumen ejecutivo

AgroFlow AI es una app móvil (Expo SDK 54 / React Native 0.81 /
expo-router 6) orientada a operadores de campo. La app **ya tiene la
UI completa para el MVP**: auth, fincas, parcelas, ciclos, cosechas,
sensores, devices, plantillas, alertas, reglas, riego, cámaras y
ajustes. Toda esa UI corre hoy contra **mocks locales** y **stores
Zustand in-memory**. El backend no existe; los `*Api.ts` de cada
feature son stubs `Promise.resolve([])`.

El frontend ya define en TypeScript:

- Las **entidades de dominio** (User, Farm, Zone, Device,
  DeviceTemplate, SensorReading, AlertRule, Alert, IrrigationPlan,
  CameraStream, etc.).
- Los **contratos de wire** (`DashboardResponse`, `CommandAck`,
  `StreamHandle`, `RealtimeEvent<T>`, `ApiError`).
- El **motor de alertas** como función pura — el backend debería
  reimplementarlo (idealmente en el server) y emitir las alertas ya
  resueltas a la app.
- El **provider de auth** con interfaz pluggable (`AuthProvider`) que
  hoy resuelve mock y mañana resolverá HTTP/JWT.

Objetivo del backend desde la perspectiva del frontend:

1. Reemplazar los stubs `fetch*` por endpoints REST reales.
2. Emitir eventos realtime (WebSocket / MQTT-over-WS / Supabase
   Realtime) sobre los topics que la app suscribe.
3. Resolver `command → ACK` para riego y actuadores.
4. Servir streams de cámara (HLS / WebRTC signaling).
5. Aplicar autorización multi-tenant por `farmId/orgId`.

---

## 2. Stack y entorno de la app

- **Runtime:** Expo SDK 54, React Native 0.81.5, React 19.1, New
  Architecture activa (`newArchEnabled: true`).
- **Navegación:** `expo-router` 6 con rutas basadas en filesystem en
  `src/app/`. Tipado de params en `src/types/routes.ts`.
- **Estado:** `zustand` 5 (sin middleware persist; persistencia
  selectiva en `expo-secure-store` o memoria).
- **Storage seguro:** `expo-secure-store` para tokens (`agroflow.*`).
- **Tema:** sistema propio (`src/theme/*`) con light/dark reactivo.
- **Tests:** `jest` + `@testing-library/react-native` (suite actual: ~204
  tests).
- **TypeScript estricto:** `tsconfig.json` con strict mode, alias `@/*` a
  `src/*`.
- **Variables de entorno (solo `EXPO_PUBLIC_*` se inyectan al bundle):**
  - `EXPO_PUBLIC_API_BASE_URL` — base del backend (vacío = modo demo).
  - `EXPO_PUBLIC_SUPABASE_URL`, `EXPO_PUBLIC_SUPABASE_ANON_KEY` —
    cuando el backend sea Supabase. Si el backend final es FastAPI
    propio (decisión del blueprint), estas se ignoran.

Lectura efectiva:

```ts
// src/services/config/env.ts
const e = process.env as Record<string, string | undefined>;
export const env = {
  apiBaseUrl: e['EXPO_PUBLIC_API_BASE_URL'] ?? '',
};
```

El switch entre mock y backend real es `isMockMode = !env.apiBaseUrl`.
El día que el backend exista, basta con setear `EXPO_PUBLIC_API_BASE_URL`
y agregar el provider HTTP que cumpla la misma interfaz.

---

## 3. Arquitectura del frontend

```
src/
├── app/                     # expo-router (filesystem routing)
│   ├── (auth)/              # login, register, forgot-password (sin tab bar)
│   ├── (tabs)/              # dashboard, farms, devices, alerts, controls, settings
│   ├── farms/[farmId]/...   # detalle de finca, zonas anidadas, cosechas, ciclos
│   ├── devices/             # listado y detalle + plantillas
│   ├── alerts/              # listado + reglas (CRUD)
│   ├── cameras/[streamId]   # player HLS
│   ├── irrigation/          # plan + comando
│   └── settings/            # preferencias por sección
├── features/                # lógica de cada dominio (componentes + hooks + api)
│   ├── auth/                # provider, validators, AuthGate, useAuth
│   ├── alerts/              # alertEngine (puro), reglas system/user, simulador dev
│   ├── camera/              # streamResolver, player, fallback
│   ├── dashboard/           # view-model, charts, hero, weather
│   ├── devices/             # cards, picker, templates form
│   ├── farms/               # FarmCard, farmsApi (stub)
│   ├── irrigation/          # IrrigationForm, summary, mode toggle, api stub
│   ├── parcels/             # ParcelForm, threshold editor, map SVG
│   ├── sensors/             # SensorTile, useSensorReadings, formatters
│   └── settings/            # secciones de ajustes
├── components/              # UI primitivos (Button, Card, Screen, FormField...)
├── hooks/                   # hooks transversales (useOnlineStatus, useDebounce...)
├── store/                   # zustand stores (un store por dominio)
├── services/
│   ├── config/env.ts        # lectura de EXPO_PUBLIC_*
│   └── storage/secureStore.ts  # wrapper de expo-secure-store
├── theme/                   # tokens (colors, spacing, radius, typography)
├── types/                   # contratos TypeScript del dominio + wire
└── mocks/                   # datos quemados que hidratan los stores
```

Reglas que el backend debe respetar para no romper la app:

1. **Las APIs del frontend (`features/*/...Api.ts`) son la única
   superficie de fetch.** Si el backend cambia un shape, basta con
   actualizar el mapper en ese archivo — los stores siguen recibiendo
   los tipos de dominio.
2. **Los stores nunca hacen `fetch` directamente.** Los hooks
   (`useDashboardData`, `useSensorReadings`, etc.) orquestan la
   hidratación contra el API y empujan al store. Esto deja al store
   testeable y al feed real intercambiable.
3. **Tipos de dominio vs. tipos de wire están separados**
   (`src/types/*` vs `src/types/api.ts`). Cuando el backend devuelva
   shapes ligeramente distintos, los mappers traducen sin contaminar
   el dominio.

---

## 4. Mapa de pantallas (expo-router)

Las rutas están declaradas y tipadas en `src/types/routes.ts`. Resumen:

| Path | Propósito | Params |
|---|---|---|
| `/(auth)/login` | Login (mock o real) | `?redirect=` |
| `/(auth)/register` | Alta de cuenta | — |
| `/(auth)/forgot-password` | Reset password (no revela existencia) | `?email=` |
| `/(tabs)` | Tab bar root → Dashboard | — |
| `/(tabs)/dashboard` | Dashboard con hero + métricas + alertas + heatmap | — |
| `/(tabs)/farms` | Listado de fincas del usuario | — |
| `/(tabs)/devices` | Tabs internos: Devices vs. Templates | — |
| `/(tabs)/alerts` | Inbox de alertas | `?severity=` |
| `/(tabs)/controls` | Toggle de actuadores (sprinkler, lights, fan…) | — |
| `/(tabs)/settings` | Ajustes (sub-secciones) | `?section=` |
| `/farms/new`, `/farms/[farmId]/edit` | CRUD finca | — |
| `/farms/[farmId]` | Detalle de finca | `?tab=overview\|zones\|sensors` |
| `/farms/[farmId]/zones/new` | Crear parcela | — |
| `/farms/[farmId]/zones/[zoneId]` | Detalle parcela | `?action=irrigate\|edit` |
| `/farms/[farmId]/zones/[zoneId]/cycles/new` | Iniciar ciclo de cosecha | — |
| `/farms/[farmId]/zones/[zoneId]/harvests/new` | Registrar cosecha | — |
| `/devices/new`, `/devices/[deviceId]` | CRUD device | — |
| `/devices/templates/[templateId]` | Plantillas (read-only si preset) | — |
| `/alerts/rules`, `/alerts/rules/new`, `/alerts/rules/[ruleId]` | CRUD reglas | — |
| `/irrigation` | Plan de riego + comando | `?zoneId=&farmId=&action=` |
| `/sensors/[sensorId]` | Detalle de sensor con histórico | `?range=24h\|7d\|30d&from=&to=` |
| `/cameras/[streamId]` | Player HLS de cámara | `?mode=live\|expanded` |
| `/settings/{account,notifications,units,sync,ai,privacy,…}` | Sub-secciones de ajustes | — |

Implicación para el backend: cada path con `[id]` espera que el id sea
válido y resoluble. La app debe poder hacer **deep link** a cualquiera
de estas rutas, lo que implica que el backend debe poder responder a un
fetch de "una sola entidad por id" sin obligar a fetchear toda la
colección.

---

## 5. Modelo de dominio y tipos TypeScript

Todos los tipos viven en `src/types/` y se re-exportan desde
`src/types/index.ts`. Esta es la fuente de verdad del dominio.

### 5.1 User

```ts
export type UserRole = 'owner' | 'agronomist' | 'operator' | 'viewer';

export interface User {
  id: string;
  email: string;
  fullName: string;
  role: UserRole;
  farmIds: string[];        // fincas a las que tiene acceso (multi-tenant)
  createdAt: string;        // ISO 8601
}
```

Notas para el backend:

- El JWT debe poder resolverse a este shape via `GET /me`.
- `farmIds` es el control de acceso natural — el backend filtra por
  él antes de devolver listados de fincas, devices, alertas, etc.
- Los roles UI hoy son `owner | agronomist | operator | viewer`; el
  blueprint usa `admin | operator | viewer | device`. **Alinear:**
  agregar `agronomist` al backend o mapear `agronomist → operator`.

### 5.2 Farm

```ts
export interface GeoPoint { latitude: number; longitude: number; }

export interface Farm {
  id: string;
  ownerId: string;
  name: string;
  location: GeoPoint;
  areaHectares: number;
  zoneIds: string[];        // denormalizado para evitar un join extra en list
  createdAt: string;
}
```

### 5.3 Zone (Parcela)

```ts
export type CropType =
  | 'tomato' | 'lettuce' | 'strawberry' | 'corn' | 'coffee'
  | 'banana' | 'pepper' | 'avocado' | 'other';

export type ParcelStatus = 'planning' | 'growing' | 'harvesting' | 'fallow';

export interface ParcelDimensions {
  widthMeters: number;
  lengthMeters: number;
  plantSpacingMeters?: number;
}

export interface Zone {
  id: string;
  farmId: string;
  name: string;
  crop: CropType;
  cropVariety?: string;
  areaHectares: number;
  dimensions?: ParcelDimensions;
  plantCount: number;
  plantingDate?: string;     // ISO
  status: ParcelStatus;
  /** @deprecated reemplazado por deviceIds. */
  sensorProfileId?: string;
  deviceIds: string[];       // N:1 con Device
  sensorIds: string[];       // sensores físicos vinculados
  cameraStreamIds: string[];
  notes?: string;
  thresholds?: ThresholdMap; // umbrales por métrica para el motor de alertas
  createdAt: string;
}
```

Implicación: el backend debe persistir el array `thresholds`. Cuando
el usuario edita umbrales, se regeneran reglas `system` (ver §11).

### 5.4 Device y DeviceTemplate

`Device` es el **nodo físico** (Raspberry Pi, ESP32). Mantiene la
correlación con MQTT vía `mqttClientId`.

```ts
export type DeviceRole =
  | 'camera' | 'sensors' | 'irrigation' | 'automation'
  | 'backup' | 'multipurpose';

export type DeviceStatus = 'online' | 'offline' | 'provisioning' | 'error';

export interface Device {
  id: string;
  farmId: string;
  parcelId?: string;
  templateId: string;
  role: DeviceRole;
  name: string;
  serialNumber?: string;
  macAddress?: string;
  firmwareVersion?: string;
  status: DeviceStatus;
  lastSeenAt?: string;       // ISO, último heartbeat
  mqttClientId?: string;
  sensorIds: string[];
  cameraStreamIds: string[];
  actuatorIds: string[];
  notes?: string;
  createdAt: string;
}
```

`DeviceTemplate` describe **qué hardware** trae el nodo y qué métricas
reporta. Es reutilizable entre muchos `Device`s:

```ts
export interface DeviceTemplate {
  id: string;
  name: string;
  description: string;
  hardware: { boardModel: BoardModel; connectivity: Connectivity[]; powerSource: PowerSource };
  peripherals: {
    cameras: { model: CameraModel; count: number; aiOnDevice?: boolean }[];
    sensors: { metric: SensorMetric; count: number; sampleEveryMinutes: number; warnBelow?: number; warnAbove?: number }[];
    actuators: { kind: ActuatorKind; count: number }[];
  };
  suggestedRoles: DeviceRole[];
  isPreset: boolean;         // presets del sistema = read-only
}
```

Si el backend agrega `DeviceTemplate` como tabla, los presets deben
sembrarse vía migration y marcarse `is_preset = true`.

### 5.5 SensorReading

```ts
export type SensorMetric =
  | 'soil_moisture' | 'soil_temperature' | 'air_temperature' | 'humidity'
  | 'ph' | 'ec' | 'light_intensity' | 'vpd'
  | 'rainfall_24h' | 'wind_speed' | 'gdd_accumulated';

export interface SensorReading {
  id: string;
  zoneId: string;
  sensorId: string;
  metric: SensorMetric;
  value: number;
  unit: string;              // '%', '°C', 'lux', 'mS/cm', ...
  takenAt: string;           // ISO
}
```

El backend persiste estas lecturas en TimescaleDB (ver blueprint §7).
Para series temporales, la app espera **buckets agregados**
(`raw | 1m | 5m | 1h | 1d`) — alineado con `TelemetryHistoryParams`
del blueprint.

### 5.6 Threshold y CropProfile

```ts
export interface MetricThreshold {
  metric: SensorMetric;
  unit: string;
  enabled: boolean;
  criticalMin?: number;
  idealMin?: number;
  idealMax?: number;
  criticalMax?: number;
}

export type ThresholdMap = Partial<Record<SensorMetric, MetricThreshold>>;
```

Cuatro puntos de corte (`criticalMin < idealMin < idealMax < criticalMax`)
y un flag `enabled` para apagar una métrica que el sensor físico no puede
medir. La UI muestra los presets agronómicos en `cropProfiles.ts` y el
usuario puede afinarlos.

### 5.7 Alert y AlertRule

```ts
export type AlertSeverity = 'info' | 'warning' | 'critical';
export type AlertCategory = 'sensor' | 'irrigation' | 'camera' | 'system';
export type AlertStatus = 'active' | 'acknowledged' | 'resolved' | 'snoozed';
export type AlertComparator = 'below' | 'above' | 'out_of_range' | 'equals';

export interface AlertTriggerContext {
  metric: SensorMetric;
  value: number;
  unit: string;
  comparator: AlertComparator;
  thresholdValue?: number;
  thresholdMin?: number;
  thresholdMax?: number;
}

export interface Alert {
  id: string;
  farmId: string;
  zoneId?: string;
  ruleId?: string;
  category: AlertCategory;
  severity: AlertSeverity;
  status: AlertStatus;
  title: string;
  message: string;
  trigger?: AlertTriggerContext;
  createdAt: string;
  acknowledgedAt?: string;
  resolvedAt?: string;
  snoozedUntil?: string;
}
```

`AlertRule` (configuración) tiene `source: 'system' | 'user'`, `scope`
discriminado (`global | farm | parcel`), `durationMinutes` y
`cooldownMinutes`. Ver §11 para el motor.

### 5.8 Harvest y HarvestCycle

```ts
export type HarvestUnit = 'kg' | 'lb' | 'units' | 'crates' | 'tons';
export type CycleStatus = 'active' | 'closed' | 'aborted';

export interface HarvestCycle {
  id: string;
  parcelId: string;
  label: string;
  startedAt: string;
  expectedEndAt?: string;
  closedAt?: string;
  status: CycleStatus;
  budgetedCost?: number;
  notes?: string;
}

export interface Harvest {
  id: string;
  parcelId: string;
  cycleId?: string;
  harvestedAt: string;
  quantity: number;
  unit: HarvestUnit;
  unitPrice?: number;
  cost?: number;
  qualityRating?: 1 | 2 | 3 | 4 | 5;
  notes?: string;
}
```

El backend hoy **no** maneja cosechas ni ciclos en el blueprint. Es
deuda — habría que extender el modelo de datos (tablas `harvest_cycles`,
`harvests`) y endpoints CRUD.

### 5.9 IrrigationPlan y CameraStream

```ts
export type IrrigationStatus = 'scheduled' | 'running' | 'completed' | 'cancelled';

export interface IrrigationWindow {
  startsAt: string;
  durationMinutes: number;
  liters: number;
}

export interface IrrigationPlan {
  id: string;
  zoneId: string;
  status: IrrigationStatus;
  windows: IrrigationWindow[];
  createdBy: string;
  createdAt: string;
}

export interface CameraStream {
  id: string;
  zoneId: string;
  name: string;
  protocol: 'hls' | 'webrtc';
  url: string;
  status: 'online' | 'offline' | 'unknown';
  lastSeenAt?: string;
}
```

> ⚠️ Hay un segundo `IrrigationPlan` en `src/features/irrigation/types.ts`
> con un shape distinto (modo + dosis + estado de comando), pensado
> para el formulario de comando — no para persistencia. El backend
> debe modelar **el plan persistido** (este shape) y devolver
> `CommandAck` para los comandos (ver §12).

---

## 6. Stores (Zustand) y ciclo de hidratación

Convención: un store por dominio (`*Store.ts`). Solo guardan datos
crudos y lookups estables. Las derivaciones (`filter/map/sort`) viven
en selectores externos dentro de `useMemo` en el componente, no como
selectores de `useStore` (evita bucles infinitos con
`useSyncExternalStore`).

| Store | Datos | Hidratación inicial | Mutaciones |
|---|---|---|---|
| `authStore` | `user`, `isAuthenticated`, `isHydrating`, `sessionStatus` | `AuthGate` llama `auth.restoreSession()` (lee SecureStore) | `setUser`, `setHydrating`, `reset` |
| `appStore` | `isOnline`, `lastSyncAt`, `activeFarmId`, `hasCriticalAlerts` | manual | `setOnline`, `markSync`, `setActiveFarm`, `setCriticalAlerts` |
| `farmsStore` | `farms[]`, `selectedFarmId` | `mockData.farms` hoy → futuro `GET /v1/fields` | `createFarm`, `updateFarm`, `deleteFarm`, `selectFarm` |
| `parcelsStore` | `parcels[]`, `cycles[]`, `harvests[]`, `sensorProfiles[]` | `mockData.*` → futuro endpoints anidados | CRUD parcela, cycle, harvest; sincroniza reglas `system` al crear/actualizar |
| `devicesStore` | `devices[]` | `mockData.devices` (con seed sintético de migración) → futuro `GET /v1/devices` | `createDevice`, `assignToParcel`, `setRole`, `setStatus` |
| `deviceTemplatesStore` | `templates[]` | presets + custom locales → futuro `GET /v1/device-templates` | CRUD plantillas custom |
| `sensorsStore` | catálogo de sensores y últimas lecturas | mock → futuro `GET /v1/sensors` + realtime | empuje de lecturas, set bulk |
| `alertsStore` | `alerts[]` (eventos) | `mockData.alerts` → futuro `GET /v1/alerts` + realtime | `acknowledge`, `resolve`, `snooze`, `reopen`, `applyEngineDecision` |
| `alertRulesStore` | `rules[]` (system + user) | vacío inicial; se siembra desde `ParcelForm` al guardar thresholds | CRUD reglas user; `replaceSystemRulesForParcel`, `removeSystemRulesForParcel` |
| `dashboardStore` | `status`, `data`, `error`, `fetchedAt` | `useDashboardState` orquesta | `startLoading`, `setData`, `setError`, `reset` |
| `dashboardSelectionStore` | `selectedFarmId`, `selectedParcelId` | auto-select primera disponible | `setSelection` |
| `controlsStore` | `states["<parcelId>::<controlId>"]` | en blanco | `setOn`, `toggle`, `resetParcel` |
| `preferencesStore` | notifications, units, sync, ai, privacy | defaults hardcoded | setters atómicos |
| `uiStore` | UI ephemeral (modales, toasts si aplica) | — | — |

Patrón de hidratación esperado desde el backend:

1. **`AuthGate`** corre primero, decide si la app entra como autenticada
   o redirige a login.
2. Cada **screen tab** dispara su propio fetch on mount (`farms`,
   `devices`, `alerts`, `dashboard`).
3. Para mantener la app "viva", el backend debe empujar eventos
   realtime que el cliente aplica al store correspondiente (ver §10).

Los stores **no persisten** con `persist` middleware. La persistencia
real es:

- Tokens y user → SecureStore.
- Resto → memoria (se rehidrata al abrir la app desde el backend).

---

## 7. Auth y sesión

### 7.1 Interfaz del provider

`features/auth/auth.ts` define la interfaz que el backend debe
satisfacer (vía un provider HTTP):

```ts
export interface AuthProvider {
  signIn: (email: string, password: string) => Promise<User>;
  signUp: (email: string, password: string, fullName?: string) => Promise<User>;
  signOut: () => Promise<void>;
  restoreSession: () => Promise<User | null>;
  requestPasswordReset: (email: string) => Promise<void>;
  subscribeAuthChanges: (handler: (user: User | null) => void) => () => void;
}
```

Errores tipados que la UI sabe renderizar:

```ts
export type AuthFailureCode =
  | 'invalid_credentials'
  | 'email_taken'
  | 'network'
  | 'unknown';

export class AuthFailure extends Error {
  code: AuthFailureCode;
}
```

El formulario captura el `AuthFailure` y muestra mensaje inline.

### 7.2 Persistencia y restore

El frontend guarda en SecureStore tres claves bajo prefijo `agroflow.`:

```ts
export const SECURE_KEYS = {
  accessToken:  'agroflow.access_token',
  refreshToken: 'agroflow.refresh_token',
  user:         'agroflow.user',
};
```

`AuthGate` corre `restoreSession()` al arrancar. Si falla o se demora
más de 5 s, entra en estado anónimo y redirige a login. **Importante:**
el backend debe permitir validar/renovar tokens sin un round trip
costoso — un `GET /v1/me` de <300 ms es suficiente.

### 7.3 Contrato esperado del backend (HTTP)

Alineado con el blueprint §10:

| Verbo | Path | Body | Respuesta |
|---|---|---|---|
| `POST` | `/v1/auth/login` | `{ email, password }` | `{ access_token, refresh_token, user: User }` |
| `POST` | `/v1/auth/refresh` | `{ refresh_token }` | `{ access_token, refresh_token }` |
| `POST` | `/v1/auth/logout` | `{ refresh_token? }` | `204` |
| `GET`  | `/v1/me` | — | `User` |
| `POST` | `/v1/auth/password-reset` | `{ email }` | `204` (no revelar existencia) |
| `POST` | `/v1/auth/register` | `{ email, password, fullName? }` | `{ access_token, refresh_token, user: User }` |

JWT: 15 min para `access_token`, 30 días para `refresh_token` (rota en
cada refresh). El cliente lo envía como `Authorization: Bearer <jwt>`.

### 7.4 Mensajes de error (códigos a respetar)

El backend debería devolver `error.code` en uno de estos valores para
que el frontend lo mapee a `AuthFailureCode` sin parsear strings:

| Backend `error.code` | Frontend `AuthFailureCode` |
|---|---|
| `auth.invalid_credentials` | `invalid_credentials` |
| `auth.email_taken` | `email_taken` |
| `validation.password_weak` | `unknown` (mensaje user-facing) |
| (network / timeout) | `network` |

---

## 8. Capa de transporte esperada (HTTP + Realtime + Streams)

### 8.1 ApiError

```ts
export type ApiErrorKind =
  | 'network' | 'auth' | 'not-found'
  | 'validation' | 'conflict' | 'server' | 'unknown';

export interface ApiError {
  kind: ApiErrorKind;
  status?: number;
  message: string;
  requestId?: string;   // header x-request-id
}
```

El backend debería devolver `x-request-id` en cada respuesta — el
frontend lo expone en pantallas de error para reporting/debugging.

### 8.2 Realtime envelopes

```ts
export type RealtimeEventKind = 'insert' | 'update' | 'delete';

export interface RealtimeEvent<T> {
  kind: RealtimeEventKind;
  table: string;   // útil para multiplexar canales
  row: T;          // shape de la entidad afectada
}

export type Unsubscribe = () => void;
```

El frontend es **agnóstico al transporte** (puede ser Supabase
Realtime, WebSocket propio, o MQTT-over-WS). El blueprint propone
MQTT-over-WS directo entre app y broker para telemetría y
WebSocket/HTTP para CRUD. La capa que abstrae esto debe exponer una
función `subscribe(table, handler) → Unsubscribe`.

### 8.3 Streams

```ts
export interface StreamHandleHls {
  kind: 'hls';
  cameraId: string;
  url: string;             // .m3u8 firmado, corto plazo
  posterUrl?: string;
  expiresAt?: string;      // ISO, refrescar antes
}

export interface StreamHandleUnsupported {
  kind: 'unsupported';
  cameraId: string;
  reason: 'webrtc-requires-development-build' | 'unknown-protocol';
  posterUrl?: string;
}

export type StreamHandle = StreamHandleHls | StreamHandleUnsupported;
```

---

## 9. Endpoints que el frontend espera del backend

Mapeo entre los stubs actuales del frontend y los endpoints REST que
deberían reemplazarlos. **Todas las rutas asumen JWT en header**.

### 9.1 Fincas y parcelas

| Frontend (stub) | Verbo | Path | Notas |
|---|---|---|---|
| `farmsApi.fetchFarms()` | `GET` | `/v1/fields` | Filtrado server-side por `org_id` del JWT |
| (faltante) | `POST` | `/v1/fields` | Body: `Omit<Farm, 'id'\|'createdAt'\|'zoneIds'>` |
| (faltante) | `PATCH` | `/v1/fields/{id}` | Patch parcial |
| (faltante) | `DELETE` | `/v1/fields/{id}` | Cascada a zonas |
| `zonesApi.fetchZonesByFarm(farmId)` | `GET` | `/v1/fields/{farmId}/zones` | |
| (faltante) | `POST` | `/v1/fields/{farmId}/zones` | `Omit<Zone, 'id'\|'createdAt'>` |
| (faltante) | `PATCH` | `/v1/zones/{id}` | Si cambia `thresholds`, server regenera reglas `system` |
| (faltante) | `DELETE` | `/v1/zones/{id}` | Cascada a ciclos, cosechas, reglas system |
| (faltante) | `GET` | `/v1/zones/{id}/dashboard` | Agregado para pantalla (ver §15) |

### 9.2 Cosechas y ciclos (no en blueprint actual)

| Verbo | Path | Notas |
|---|---|---|
| `GET/POST` | `/v1/zones/{id}/cycles` | `HarvestCycle` |
| `PATCH` | `/v1/cycles/{id}` | Cerrar ciclo: `{ status: 'closed', closedAt }` |
| `GET/POST` | `/v1/zones/{id}/harvests` | `Harvest`, filtrable por `cycleId` |
| `DELETE` | `/v1/harvests/{id}` | |
| `GET` | `/v1/zones/{id}/harvest-summary?cycleId=&from=&to=` | Devuelve `HarvestSummary` |

### 9.3 Devices y plantillas

| Frontend | Verbo | Path | Notas |
|---|---|---|---|
| (faltante) | `GET` | `/v1/devices?farmId=` | Listado |
| (faltante) | `POST` | `/v1/devices/register` | Devuelve credenciales MQTT (alineado con blueprint) |
| (faltante) | `PATCH` | `/v1/devices/{id}` | parcel assignment, rol, nombre |
| (faltante) | `DELETE` | `/v1/devices/{id}` | |
| (faltante) | `POST` | `/v1/devices/{id}/rotate-credentials` | |
| (faltante) | `GET/POST` | `/v1/device-templates` | Plantillas; presets read-only |
| (faltante) | `PATCH/DELETE` | `/v1/device-templates/{id}` | Solo custom |

### 9.4 Sensores y telemetría

| Frontend | Verbo | Path | Notas |
|---|---|---|---|
| `sensorsApi.fetchSensorReadings(zoneId)` | `GET` | `/v1/telemetry/history?zone_id=&from=&to=&bucket=` | Series para detalle de sensor |
| (faltante) | `GET` | `/v1/sensors?zoneId=&deviceId=` | Catálogo lógico |

Detalle de sensor (`/sensors/[sensorId]?range=24h|7d|30d`) espera
buckets diferentes:

| `range` | `bucket` recomendado |
|---|---|
| `24h` | `5m` |
| `7d` | `1h` |
| `30d` | `1d` |

### 9.5 Alertas

| Frontend | Verbo | Path | Notas |
|---|---|---|---|
| `alertsApi.fetchAlerts(farmId)` | `GET` | `/v1/alerts?farmId=&status=&severity=&category=` | Paginado |
| `alertsStore.acknowledge()` | `POST` | `/v1/alerts/{id}/ack` | |
| `alertsStore.resolve()` | `POST` | `/v1/alerts/{id}/resolve` | |
| `alertsStore.snooze()` | `POST` | `/v1/alerts/{id}/snooze` | Body: `{ until: ISO }` |
| `alertsStore.reopen()` | `POST` | `/v1/alerts/{id}/reopen` | |

### 9.6 Reglas de alerta

| Frontend | Verbo | Path | Notas |
|---|---|---|---|
| (faltante) | `GET` | `/v1/alert-rules?farmId=&parcelId=&source=` | |
| (faltante) | `POST` | `/v1/alert-rules` | Solo `source='user'` desde la UI |
| (faltante) | `PATCH` | `/v1/alert-rules/{id}` | `system` solo permite toggle `enabled` |
| (faltante) | `DELETE` | `/v1/alert-rules/{id}` | Solo `source='user'` |

### 9.7 Riego y comandos

| Frontend | Verbo | Path | Notas |
|---|---|---|---|
| `irrigationApi.fetchIrrigationPlans(zoneId)` | `GET` | `/v1/zones/{id}/irrigation-plans` | |
| (faltante) | `POST` | `/v1/zones/{id}/irrigation-plans` | Crear plan programado |
| Form de comando inmediato | `POST` | `/v1/commands/irrigation/run` | Body alineado con `IrrigationCommandRequest`. Devuelve `CommandAck`. |
| Toggle de actuador | `POST` | `/v1/commands/actuator` | Body: `{ deviceId, actuatorId, action: 'on'\|'off'\|'pulse', duration_s? }`. Devuelve `CommandAck`. |

### 9.8 Cámaras

| Frontend | Verbo | Path | Notas |
|---|---|---|---|
| `camerasApi.fetchCameraStreams(zoneId)` | `GET` | `/v1/zones/{id}/camera-streams` | Catálogo |
| `streamService.openStream(cameraId)` | `POST` | `/v1/cameras/{id}/open` | Devuelve `StreamHandle` (HLS firmado) |

### 9.9 Preferencias y dashboard

| Frontend | Verbo | Path | Notas |
|---|---|---|---|
| `preferencesStore` | `GET/PUT` | `/v1/me/preferences` | Persiste preferencias server-side cuando se decida |
| `useDashboardData` | `GET` | `/v1/zones/{id}/dashboard?range=24h` | Ver shape en §15 |

---

## 10. Realtime / push (sensores, alertas, comandos)

El frontend asume tres canales realtime distintos:

1. **Telemetría (sensores).** La app suscribe lecturas crudas (o el
   último bucket) por parcela. Alineado con MQTT
   `agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading`.
   Cliente: `useSensorReadings` empuja al `sensorsStore` y dispara
   re-render de las cards.

2. **Estado de actuadores.** El frontend asume que cada actuador
   publica `retain=true` su último estado al topic
   `.../<actuatorId>/state`. Cuando un cliente nuevo se conecta, ya
   ve el estado actual sin esperar el próximo cambio. Esto evita que
   la UI muestre "Apagado" cuando está encendido.

3. **Alertas.** Cualquier alerta nueva debe llegar push (`RealtimeEvent<Alert>`
   con `kind: 'insert'`). El `alertsStore.applyEngineDecision` está
   pensado para aplicarlas de una sola pasada. Cuando una alerta cambia
   de `status` (ack/resolve/snooze), llega un `update`.

Implicación clave: **el motor de alertas debería correr en backend**
para que todas las apps del usuario reciban la misma alerta. La
implementación cliente actual (`features/alerts/alertEngine.ts`) sirve
como referencia funcional, y es la que debe portarse al server.

---

## 11. Reglas y motor de alertas (hoy en cliente)

### 11.1 Reglas: shape y origen

```ts
export type AlertRuleSource = 'system' | 'user';
export type AlertRuleScope =
  | { kind: 'farm';   farmId: string }
  | { kind: 'parcel'; farmId: string; parcelId: string }
  | { kind: 'global' };

export type AlertRuleComparator = 'below' | 'above' | 'out_of_range' | 'equals';
```

- **`system`**: auto-generadas al guardar `thresholds` en una parcela.
  Read-only en UI salvo enable/disable. El frontend las genera con
  `buildSystemRulesForParcel({ parcel, thresholds })`. El backend debe
  hacer lo mismo al persistir umbrales (idempotente: sincronizar
  reglas system vs. nuevos thresholds).
- **`user`**: creadas a mano por el operador. CRUD completo desde UI.

Campos clave de la regla:

```ts
{
  durationMinutes: number;   // condición debe sostenerse N min antes de disparar
  cooldownMinutes: number;   // mín entre disparos consecutivos por misma regla
  channels: ('in_app' | 'push' | 'email' | 'sms')[];
  titleTemplate?: string;    // tokens: {parcel} {farm} {value} {min} {max} {threshold}
  messageTemplate?: string;
}
```

### 11.2 Motor (`evaluateReading`)

Función pura `EngineContext → EngineDecision`. Lógica:

1. Filtrar reglas aplicables (scope vs. parcela, `enabled=true`, `metric` matching).
2. Evaluar `comparator`:
   - `below`: `v < threshold`.
   - `above`: `v > threshold`.
   - `out_of_range`: `v < thresholdMin || v > thresholdMax`.
   - `equals`: `v === threshold`.
3. Si dispara y **no hay alerta `active|acknowledged` para la misma
   regla en la misma parcela dentro del cooldown** → crear candidato.
4. Si la lectura volvió al rango y existe alerta activa → marcar para
   auto-resolve.

El backend debería:

- Reimplementar este motor sobre las lecturas que llegan por MQTT.
- Emitir alertas resueltas (con título/mensaje ya resuelto desde
  templates).
- Mantener idempotencia: si el backend cae y se reinicia, no debe
  re-disparar alertas ya activas.

### 11.3 Sincronización thresholds ↔ reglas system

Cuando el frontend crea/actualiza una parcela con thresholds:

```ts
// store/parcelsStore.ts (después de mutar la parcela)
syncSystemRules(parcel) →
  rulesStore.replaceSystemRulesForParcel(parcel.id, nextRules)
```

El backend debe replicar este contrato: `PATCH /v1/zones/{id}` con
`thresholds` debe regenerar (y no duplicar) las reglas `system` para
esa parcela, preservando el flag `enabled` si el usuario lo había
apagado manualmente.

---

## 12. Riego: contrato de comandos y estados

### 12.1 Request → ACK

```ts
export type IrrigationCommandMode = 'manual' | 'automatic';

export interface IrrigationCommandRequest {
  zoneId: string;
  mode: IrrigationCommandMode;
  durationMinutes?: number;
  schedule?: string;       // ISO 8601 si es programado
}

export type CommandStatus = 'pending' | 'accepted' | 'executed' | 'failed';

export interface CommandAck {
  commandId: string;
  status: CommandStatus;
  timestamp: string;       // ISO
  reason?: string;         // libre cuando status='failed'
}
```

Implementación esperada del backend:

1. Validar permiso del usuario sobre la zona y disponibilidad
   (`tankLitersAvailable`, `userCanIrrigateZone`).
2. Generar `commandId` (UUID).
3. Publicar a MQTT `.../<actuatorId>/command` con payload alineado al
   blueprint (`cmd_id`, `ts`, `action`, `duration_s`, `actor`).
4. Devolver `CommandAck` con `status='pending'` y `commandId`.
5. A medida que el device responde, emitir realtime updates del
   `CommandAck` (channel: `commands`).

### 12.2 Estados extendidos UI

El frontend tiene un superset de estados por zona:

```ts
type IrrigationZoneStatus =
  | 'idle' | 'pending' | 'success' | 'error'   // del comando
  | 'running' | 'forbidden';                    // contexto operativo
```

El backend debe poder informar `running` (basado en el `state` retenido
del actuador) y `forbidden` (basado en permisos del rol del usuario).

### 12.3 Validaciones que la UI hace (y el backend debe re-validar)

```ts
interface IrrigationConstraints {
  maxValveDurationMin: number;
  minValveDurationMin: number;
  tankLitersAvailable: number | null;
  userCanIrrigateZone: boolean;
}
```

El backend nunca debe confiar en que el frontend filtró — re-validar
todo en el handler de comando.

---

## 13. Cámaras y streaming

- Catálogo de cámaras por zona: `GET /v1/zones/{id}/camera-streams`.
- Abrir un stream: `POST /v1/cameras/{id}/open` devuelve `StreamHandle`.
- Frontend usa `expo-video`/`expo-av` para HLS (`.m3u8`).
- WebRTC actualmente devuelve `kind: 'unsupported'` → la UI muestra
  `CameraFallbackCard` (poster + mensaje "requiere development build").

Heurística de freshness ya implementada en cliente:

```ts
// streamResolver.ts
// < 5s   → status reportado
// 5–15s  → buffering
// > 15s  → offline
```

Implicación: el backend (o el broker) debería emitir un timestamp
`lastFrameAt` por cámara — vía MQTT retain o en el `StreamHandle`.

Tokens HLS: el backend firma URLs con expiración corta (1–5 min) y la
app las refresca antes del `expiresAt` declarado.

---

## 14. Devices y plantillas (provisioning)

Flujo de alta de un Device en la app:

1. Operador selecciona una `DeviceTemplate` (preset o custom).
2. Llena `name`, `serialNumber?`, `macAddress?`, asigna a una parcela
   (opcional al alta).
3. App envía `POST /v1/devices/register` con `{ templateId, name, ...,
   provisionToken? }`.
4. Backend devuelve `Device` + **credenciales MQTT** (username/password
   o cert/key) para que el operador las configure en el RPi.
5. Device entra en `status: 'provisioning'` hasta el primer heartbeat,
   que lo mueve a `online`. El frontend lo refleja en tiempo real
   (subscribe a `RealtimeEvent<Device>`).

Asignación a parcela:

```ts
// devicesStore.assignToParcel(deviceId, parcelId)
// + parcelsStore.updateParcel({ deviceIds: [...] })
```

> Nota: el frontend deja explícitamente esta orquestación en manos del
> caller (no acopla los dos stores). El backend debería hacerlo
> atómico — `PATCH /v1/devices/{id}` con `parcelId` actualiza ambos
> lados.

---

## 15. Dashboard: view-model y agregados

### 15.1 Forma del payload esperado

El frontend deriva hoy el dashboard en cliente, pero la wire-shape
deseada está en `src/types/api.ts`:

```ts
export interface DashboardResponse {
  farmId: string;
  updatedAt: string;
  metrics: DashboardMetricDto[];
}

export interface DashboardMetricDto {
  key: string;                       // 'soil-moisture' | 'temperature' | ...
  value: number | string;
  unit?: string;
  status: 'ok' | 'warning' | 'critical' | 'offline';
  delta?: number | null;
  updatedAt?: string | null;
  sparkline?: number[];              // 12 puntos típicamente
}
```

### 15.2 View-model que la pantalla consume

Más rico que el wire shape — el mapper completa con datos locales
(crop info derivado de la parcela, weather mock):

```ts
interface DashboardViewModel extends DashboardData {
  farmId: string;
  farmName: string;
  parcelId: string;
  parcelName: string;
  crop: DashboardCropInfo;           // type, label, glyph, daysSincePlanting...
  series: TimeSeries[];              // 24 puntos por métrica
  heatmap: ParcelHeatmapData;        // grid n×m con value 0–1 + status
}
```

Series esperadas (`TimeSeriesMetricKey`):

- `soil_moisture` — ideal/critical bands del thresholds del cultivo.
- `air_temperature`
- `humidity`
- `rainfall_24h` — solo positivo, mayormente cero.

El endpoint sugerido `GET /v1/zones/{id}/dashboard?range=24h` debería
devolver:

```jsonc
{
  "zoneId": "z_001",
  "farmId": "f_001",
  "updatedAt": "2026-05-20T15:00:00Z",
  "hero": { "status": "atencion", "healthIndex": 78 },
  "metrics": [ /* DashboardMetricDto[] */ ],
  "series": [ /* TimeSeries[] con idealMin/Max y criticalMin/Max */ ],
  "heatmap": {
    "rows": 6, "cols": 5,
    "metric": "soil_moisture", "unit": "%",
    "cells": [ { "row": 0, "col": 0, "value": 0.42, "status": "ok" } ]
  },
  "alerts": [ /* últimas 5 alertas activas, formato DashboardAlert */ ],
  "weather": [ /* slots now/next12h/next3d */ ],
  "tasks": { "todayCount": 2, "pendingApprovalCount": 0 },
  "connection": "online"
}
```

Hasta que ese endpoint exista, el frontend genera series mock
determinísticas por `parcelId` (PRNG xmur3 + mulberry32). Cuando
llegue el backend real, basta con reemplazar `buildAllSeries` por una
llamada al endpoint.

---

## 16. Preferencias de usuario

`preferencesStore` agrupa 5 secciones (notifications, units, sync, ai,
privacy). Hoy viven en memoria. Si el backend va a sincronizar
preferencias entre dispositivos del mismo usuario:

```
GET  /v1/me/preferences         → { notifications, units, sync, ai, privacy }
PUT  /v1/me/preferences         → idempotente, devuelve estado nuevo
```

Defaults relevantes para el operador típico:

| Sección | Default |
|---|---|
| `notifications.pushEnabled` | `true` |
| `notifications.criticalAlerts` | `true` (locked, no se puede silenciar) |
| `units.system` | `metric` |
| `units.language` | `es` |
| `sync.wifiOnly` | `true` |
| `ai.autoApply` | `lowRisk` |
| `ai.confidenceThreshold` | `70` |

Nota: `criticalAlerts` no se puede silenciar — el backend debería
ignorar cualquier intento de desactivarlo y devolverlo `true` siempre.

---

## 17. Errores, offline y reintentos

### 17.1 ApiError → UI

Cada `*Api.ts` debería mapear errores HTTP a `ApiError`:

```ts
function toApiError(resp: Response, body: any): ApiError {
  if (resp.status === 401 || resp.status === 403) return { kind: 'auth', status: resp.status, message: body?.error?.message ?? 'No autorizado' };
  if (resp.status === 404) return { kind: 'not-found', status: 404, message: 'No encontrado' };
  if (resp.status === 409) return { kind: 'conflict', status: 409, message: body?.error?.message ?? 'Conflicto' };
  if (resp.status === 422 || resp.status === 400) return { kind: 'validation', status: resp.status, message: body?.error?.message ?? 'Validación' };
  if (resp.status >= 500) return { kind: 'server', status: resp.status, message: 'Error del servidor' };
  return { kind: 'unknown', status: resp.status, message: body?.error?.message ?? 'Error desconocido' };
}
```

### 17.2 Offline

Hook `useOnlineStatus` y `appStore.isOnline` permiten:

- Mostrar banner offline en dashboard.
- Bloquear acciones que requieren online (riego inmediato, abrir cámara).
- Reintento manual mediante CTA en el banner.

Estrategia recomendada para el backend:

- **Idempotencia obligatoria** en endpoints de comando (header
  `Idempotency-Key`). Si la app reintenta tras un timeout, el backend
  devuelve el mismo `commandId` en lugar de crear duplicados.
- **Rate limit** sano en `/v1/auth/login` (5 intentos / 5 min por IP).

### 17.3 Stale-while-revalidate

El `dashboardStore` mantiene `data` y `fetchedAt` para renderizar el
último payload exitoso mientras se hace refresh. El backend no necesita
nada especial, pero `Cache-Control` y `ETag` ayudan.

---

## 18. Mocks y modo demo

Toda la UI funciona sin backend gracias a:

- `src/mocks/index.ts` → exporta `mockData` con farms, zones, devices,
  alerts, harvest cycles, harvests, sensor profiles.
- `src/mocks/seedDevices.ts` → genera devices sintéticos a partir de las
  zones que tenían `sensorProfileId` (migración legacy).
- `src/features/auth/mock-auth.json` → usuarios de prueba.

Credenciales demo:

- `emanuel@agroflow.dev` / `AgroFlow2026!`
- `ana@finca-andes.co` / `Cosecha2026`

Cuando el backend esté disponible y se setea `EXPO_PUBLIC_API_BASE_URL`,
`isMockMode = false` y los stores deberían hidratarse desde HTTP en
lugar de mocks. La migración por feature: reemplazar el bloque
`useStore(create((set) => ({ farms: mockData.farms, ... })))` por una
hidratación desde `farmsApi.fetchFarms()` dentro de un hook
(`useFarmsHydration`) que corra al montar el `(tabs)` layout.

---

## 19. Discrepancias y deuda de alineación

| Tema | Frontend dice | Backend blueprint dice | Acción sugerida |
|---|---|---|---|
| Nombre de "finca" | `Farm` | `field` | OK con mapper en API layer. Mantener `farm_id` en URLs es opcional. |
| Nombre de "parcela" | `Zone` | `zone` | OK, mismo nombre. UI sigue diciendo "Parcela". |
| Roles | `owner \| agronomist \| operator \| viewer` | `admin \| operator \| viewer \| device` | Alinear: agregar `agronomist` o mapear a `operator` en backend. |
| Severity | `info \| warning \| critical` | `low \| med \| high \| critical` | Adoptar el set del frontend o mapear bidireccionalmente. |
| Comparator de reglas | `below \| above \| out_of_range \| equals` | (no lo detalla) | Adoptar el del frontend. |
| `AlertCategory` | `sensor \| irrigation \| camera \| system` | (no lo detalla) | Adoptar el del frontend. |
| `Device.role` | 6 valores (`camera`, `sensors`, etc.) | `type: pi\|mcu\|camera` | Extender backend con `role` rico; mantener `type` para hardware genérico. |
| `DeviceTemplate` | Entidad completa con presets | No existe | Agregar tabla `device_templates`. Sembrar presets. |
| Acciones de actuador | `on \| off \| pulse` | mismo | OK. |
| Cosechas y ciclos | Modelado completo (`Harvest`, `HarvestCycle`, `HarvestSummary`) | No existe | Agregar al backend si el MVP los necesita en server. |
| Camera streams (HLS firmado) | `StreamHandle` con `expiresAt` | Sin detalle | Diseñar endpoint `POST /v1/cameras/{id}/open`. |
| Preferencias por usuario | Store local | No existe | Decidir si se sincronizan server-side. |
| Threshold model | 4 puntos (`criticalMin/idealMin/idealMax/criticalMax`) por métrica | (no lo detalla) | Persistir tal cual en `zones.thresholds_json`. |

---

## 20. Checklist mínimo del backend para desbloquear la app

Prioridad alta (sin esto la app sigue contra mocks):

- [ ] Auth: `POST /v1/auth/login`, `POST /v1/auth/refresh`, `GET /v1/me`
      con JWT 15 min / refresh 30 días.
- [ ] Multi-tenant: filtrar por `org_id`/`farmIds` resuelto del JWT.
- [ ] CRUD de **fincas** y **parcelas** con persistencia de
      `thresholds` como JSON.
- [ ] CRUD de **devices** + alta con credenciales MQTT
      (`/v1/devices/register`).
- [ ] CRUD de **alert rules** + auto-generación de reglas `system` al
      cambiar thresholds (idempotente, preservar `enabled`).
- [ ] Listado y ciclo de vida de **alertas** (`ack`, `resolve`,
      `snooze`, `reopen`) con realtime push.
- [ ] Comando de riego `POST /v1/commands/irrigation/run` →
      `CommandAck` + realtime updates por `commandId`.

Prioridad media (mejora UX significativamente):

- [ ] Telemetría: `GET /v1/telemetry/history` con buckets `5m/1h/1d`.
- [ ] Endpoint agregado `GET /v1/zones/{id}/dashboard` con shape
      detallado en §15.
- [ ] Plantillas de device (`/v1/device-templates`) con presets
      sembrados.
- [ ] Cámaras: `GET /v1/zones/{id}/camera-streams` + `POST
      /v1/cameras/{id}/open` con HLS firmado y `expiresAt`.
- [ ] Cosechas y ciclos: CRUD + `HarvestSummary`.

Prioridad baja (cuando el MVP madure):

- [ ] Preferencias server-side `/v1/me/preferences`.
- [ ] Auditoría `/v1/audit` accesible desde la UI (pantalla de
      "Actividad").
- [ ] Continuous aggregates de Timescale (1m/1h/1d) para acelerar
      detalles de sensor.

---

## Anexos

### A. Tabla rápida de archivos de tipo

| Archivo | Define |
|---|---|
| `src/types/user.ts` | `User`, `UserRole` |
| `src/types/farm.ts` | `Farm`, `GeoPoint` |
| `src/types/zone.ts` | `Zone`, `CropType`, `ParcelStatus`, `ParcelDimensions` |
| `src/types/sensor.ts` | `SensorMetric`, `SensorReading` |
| `src/types/sensorProfile.ts` | `SensorProfile` (legacy, en migración a `DeviceTemplate`) |
| `src/types/device.ts` | `Device`, `DeviceRole`, `DeviceStatus` |
| `src/types/deviceTemplate.ts` | `DeviceTemplate` y subtipos de hardware |
| `src/types/cropProfile.ts` | `CropProfile`, `MetricThreshold`, `ThresholdMap` |
| `src/types/harvest.ts` | `Harvest`, `HarvestCycle`, `HarvestSummary`, `HarvestUnit` |
| `src/types/irrigation.ts` | `IrrigationPlan`, `IrrigationWindow`, `IrrigationStatus` |
| `src/types/alert.ts` | `Alert`, `AlertSeverity`, `AlertStatus`, `AlertCategory`, `AlertTriggerContext` |
| `src/types/alertRule.ts` | `AlertRule`, `AlertRuleScope`, `AlertRuleComparator`, `AlertChannel` |
| `src/types/camera.ts` | `CameraStream`, `CameraProtocol`, `CameraStatus` |
| `src/types/api.ts` | Wire shapes: `ApiError`, `DashboardResponse`, `IrrigationCommandRequest`, `CommandAck`, `StreamHandle`, `RealtimeEvent<T>` |
| `src/types/store.ts` | Estados de stores: `AppStatus`, `AuthState`, `DashboardStoreState`, `IrrigationDraft`, `IrrigationFormErrors` |
| `src/types/routes.ts` | Params tipados por ruta de expo-router |

### B. Tabla rápida de stubs API

| Archivo | Función | Endpoint sugerido |
|---|---|---|
| `src/features/farms/farmsApi.ts` | `fetchFarms()` | `GET /v1/fields` |
| `src/features/zones/zonesApi.ts` | `fetchZonesByFarm(farmId)` | `GET /v1/fields/{farmId}/zones` |
| `src/features/sensors/sensorsApi.ts` | `fetchSensorReadings(zoneId)` | `GET /v1/telemetry/history?zone_id=` |
| `src/features/alerts/alertsApi.ts` | `fetchAlerts(farmId)` | `GET /v1/alerts?farmId=` |
| `src/features/cameras/camerasApi.ts` | `fetchCameraStreams(zoneId)` | `GET /v1/zones/{id}/camera-streams` |
| `src/features/irrigation/irrigationApi.ts` | `fetchIrrigationPlans(zoneId)` | `GET /v1/zones/{id}/irrigation-plans` |

### C. Glosario rápido (frontend ↔ backend)

| Término UI | Tipo TS | Tabla backend (blueprint) | Topic MQTT |
|---|---|---|---|
| Finca | `Farm` | `fields` | — |
| Parcela | `Zone` | `zones` | — |
| Nodo / dispositivo | `Device` | `devices` | `agroflow/<org>/<dev>/heartbeat` |
| Sensor | sensor lógico (parte de Device) | `sensors` | `agroflow/<org>/<field>/<zone>/<sensor>/reading` |
| Actuador | actuator lógico (parte de Device) | `actuators` | `agroflow/<org>/<field>/<zone>/<act>/state` + `/command` |
| Regla de alerta | `AlertRule` | `rules` (kind='alert') | — |
| Plan de riego | `IrrigationPlan` | `rules` (kind='irrigation') + `commands` | `.../actuator/command` |
| Alerta | `Alert` | `alerts` | `.../zone/alert` |
| Lectura | `SensorReading` | `telemetry_readings` (hypertable) | `.../sensor/reading` |
| Cosecha | `Harvest` | (deuda) | — |
| Ciclo | `HarvestCycle` | (deuda) | — |
| Plantilla de nodo | `DeviceTemplate` | (deuda) | — |

---

*Fin del documento — preguntas y deltas, anótalas en la sección
[Discrepancias y deuda de alineación](#19-discrepancias-y-deuda-de-alineacion).*
