// fttune, part of the page
// Values in the units a person chose (Preferences, Units) or, where they chose none, in those the ECU's own screen is
// set to: FT Manager's measurement units, kept in the tune (/api/state and a log's summary give them as "display",
// with the fuel's stoichiometric ratio and density). Only what is shown is converted: a table's cells and axes, a
// setting, what is sent to the ECU and what an agent reads stay in the units the ECU keeps them in.

import { prefs } from './core.js';
import { t } from './i18n.js';

const LB = 453.59237;                   // g in a pound
const GALLON = 3.785411784;             // L in a US gallon
// Each kind of value: the unit the ECU keeps it in, and each unit it can be shown in, as FT Manager offers them for the
// ECU's screen: [factor (or what makes it of the fuel), offset, decimals more (or fewer) than the kept unit's].
export const KINDS = {
  pressure: { kept: 'bar', units: { bar: [1, 0, 0], psi: [14.5037738, 0, -1], kPa: [100, 0, -2] } },
  temperature: { kept: '°C', units: { '°C': [1, 0, 0], '°F': [1.8, 32, 0] } },
  speed: { kept: 'km/h', units: { 'km/h': [1, 0, 0], mph: [0.621371192, 0, 0] } },
  lambda: { kept: 'λ', units: { 'λ': [1, 0, 0], AFR: [(fuel) => fuel.stoich, 0, -1] } },
  power: { kept: 'kW', units: { kW: [1, 0, 0], PS: [1 / 0.73549875, 0, -1], hp: [1 / 0.74569987, 0, -1] } },
  torque: { kept: 'Nm', units: { Nm: [1, 0, 0], 'kgf·m': [1 / 9.80665, 0, 1], 'lb·ft': [1 / 1.3558179, 0, 0] } },
  fuel_flow: { kept: 'lb/h', units: { 'L/min': [(fuel) => LB / 1000 / fuel.density / 60, 0, 2], 'L/h': [(fuel) => LB / 1000 / fuel.density, 0, 0],
    GPM: [(fuel) => LB / 1000 / fuel.density / GALLON / 60, 0, 2], GPH: [(fuel) => LB / 1000 / fuel.density / GALLON, 0, 0],
    'cc/min': [(fuel) => LB / fuel.density / 60, 0, -1], 'lb/h': [1, 0, 0] } },
  air_flow: { kept: 'g/s', units: { 'g/s': [1, 0, 0], 'lb/min': [60 / LB, 0, 1] } },
};
const KIND_OF = new Map(Object.entries(KINDS).map(([kind, { kept }]) => [kept, kind]));

/** A unit as the page writes it: metric horsepower is "cv" where it is called so. */
export const unitSaid = (unit) => (unit === 'PS' ? t('PS') : unit);

const same = (unit) => ({ unit, kind: KIND_OF.get(unit) || null, value: (value) => value, decimals: (decimals) => decimals });

/** How a value the ECU keeps in ``unit`` is shown: {unit, kind, value(v), decimals(d)}. ``display``: what the ECU's
 *  screen is set to and its fuel (a log's summary, or /api/state). A unit of no kind here is shown as it is. */
export function shownAs(unit, display) {
  const kind = KIND_OF.get(unit);
  if (!kind) return same(unit);
  const chosen = (prefs().units || {})[kind];
  const wanted = chosen && chosen !== 'ecu' ? chosen : (display && display.ecu && display.ecu[kind]) || unit;
  const how = KINDS[kind].units[wanted];
  if (!how || wanted === unit) return same(unit);
  const factor = typeof how[0] === 'function' ? how[0](display || {}) : how[0], [, offset, more] = how;
  if (!Number.isFinite(factor)) return same(unit);               // (a flow in litres with no fuel to say its density)
  return { unit: unitSaid(wanted), kind, value: (value) => (typeof value === 'number' ? value * factor + offset : value),
    decimals: (decimals) => Math.max(0, (decimals ?? 2) + more) };
}
