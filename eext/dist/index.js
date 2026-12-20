/*
 * lceda-ai-bridge: EasyEDA Pro (嘉立创 EDA 专业版) Extension Bridge
 * Compiled as classic IIFE assigning global `edaEsbuildExportName` so EasyEDA Pro's
 * extension loader binds `activate`, `connectBridge`, `disconnectBridge`, and `showStatus`.
 */
var edaEsbuildExportName = (function () {
  "use strict";

  var DEFAULT_WS_URI = "ws://127.0.0.1:18570/ws/eda";
  var WS_ID = "lceda_ai_bridge";
  var RECONNECT_INTERVAL_MS = 5000;

  var MM_TO_MIL = 1000 / 25.4;
  var MIL_TO_MM = 25.4 / 1000;

  var LAYER_MAP = {
    top: 1,
    "top_layer": 1,
    "top-layer": 1,
    toplayer: 1,
    bottom: 2,
    "bottom_layer": 2,
    "bottom-layer": 2,
    bottomlayer: 2,
    top_silkscreen: 3,
    "top-silkscreen": 3,
    topsilk: 3,
    bottom_silkscreen: 4,
    "bottom-silkscreen": 4,
    bottomsilk: 4,
    top_solder_mask: 5,
    bottom_solder_mask: 6,
    top_paste_mask: 7,
    bottom_paste_mask: 8,
    top_assembly: 9,
    bottom_assembly: 10,
    board_outline: 11,
    "board-outline": 11,
    outline: 11,
    multi: 12,
    "multi_layer": 12,
    document: 13,
    mechanical: 14,
    inner1: 15,
    inner_1: 15,
    inner2: 16,
    inner_2: 16,
    inner3: 17,
    inner_3: 17,
    inner4: 18,
    inner_4: 18
  };

  var state = {
    wsUri: DEFAULT_WS_URI,
    clientId: "eda-" + Math.random().toString(36).slice(2, 10),
    connected: false,
    connecting: false,
    manualDisconnect: false,
    lastError: "",
    reconnectTimer: null,
    connectTimer: null,
    activeStarted: false
  };

  function getEda() {
    if (typeof eda !== "undefined" && eda) {
      return eda;
    }
    if (typeof globalThis !== "undefined" && globalThis.eda) {
      return globalThis.eda;
    }
    return null;
  }

  function mmToMil(mm) {
    var n = Number(mm);
    if (!isFinite(n)) {
      throw new Error("Invalid millimeter value: " + mm);
    }
    return Number((n * MM_TO_MIL).toFixed(4));
  }

  function milToMm(mil) {
    var n = Number(mil);
    if (!isFinite(n)) {
      return 0;
    }
    return Number((n * MIL_TO_MM).toFixed(4));
  }

  function resolveLayer(layer) {
    if (typeof layer === "number" && isFinite(layer)) {
      return layer;
    }
    if (typeof layer === "string") {
      var trimmed = layer.trim();
      if (/^\d+$/.test(trimmed)) {
        return parseInt(trimmed, 10);
      }
      var key = trimmed.toLowerCase().replace(/\s+/g, "_");
      if (Object.prototype.hasOwnProperty.call(LAYER_MAP, key)) {
        return LAYER_MAP[key];
      }
    }
    return 1;
  }

  function resolvePinType(pinType) {
    var map = {
      in: "IN",
      input: "IN",
      out: "OUT",
      output: "OUT",
      bi: "BI",
      io: "BI",
      bidirectional: "BI",
      passive: "Passive",
      open_collector: "Open Collector",
      open_emitter: "Open Emitter",
      power: "Power",
      pwr: "Power",
      ground: "Ground",
      gnd: "Ground",
      hiz: "HIZ",
      terminator: "Terminator",
      undefined: "Undefined"
    };
    if (!pinType) return "Passive";
    var k = String(pinType).trim().toLowerCase().replace(/[\s-]+/g, "_");
    return map[k] || String(pinType);
  }

  function resolvePinShape(shape) {
    var map = {
      none: "None",
      inverted: "Inverted",
      clock: "Clock",
      inverted_clock: "Inverted Clock"
    };
    if (!shape) return "None";
    var k = String(shape).trim().toLowerCase().replace(/[\s-]+/g, "_");
    return map[k] || String(shape);
  }

  function arrayBufferToBase64(buffer) {
    var bytes = new Uint8Array(buffer);
    if (typeof Buffer !== "undefined") {
      return Buffer.from(bytes).toString("base64");
    }
    var binary = "";
    var chunkSize = 0x8000;
    for (var i = 0; i < bytes.length; i += chunkSize) {
      var chunk = bytes.subarray(i, i + chunkSize);
      binary += String.fromCharCode.apply(null, chunk);
    }
    return btoa(binary);
  }

  function isBinaryBlob(val) {
    if (!val || typeof val !== "object") return false;
    if (typeof val.arrayBuffer === "function" && typeof val.size === "number") {
      return true;
    }
    var tag = Object.prototype.toString.call(val);
    return tag === "[object Blob]" || tag === "[object File]";
  }

  function toCamelFromGetState(methodName) {
    var raw = methodName.slice("getState_".length);
    if (!raw) return methodName;
    return raw.charAt(0).toLowerCase() + raw.slice(1);
  }

  function extractGetStateObject(obj) {
    var out = {};
    var seen = Object.create(null);
    var proto = obj;
    var depth = 0;
    while (proto && proto !== Object.prototype && depth < 5) {
      var keys = Object.getOwnPropertyNames(proto);
      for (var i = 0; i < keys.length; i++) {
        var k = keys[i];
        if (seen[k] || k.indexOf("getState_") !== 0) continue;
        seen[k] = true;
        if (typeof obj[k] === "function" && obj[k].length === 0) {
          try {
            var val = obj[k]();
            var field = toCamelFromGetState(k);
            out[field] = val;
          } catch (_err) {
            // ignore inaccessible getter
          }
        }
      }
      proto = Object.getPrototypeOf(proto);
      depth += 1;
    }
    return out;
  }

  async function serializeAsync(val, depth) {
    if (depth === undefined) depth = 0;
    if (val === null || val === undefined) return val;
    var t = typeof val;
    if (t === "string" || t === "number" || t === "boolean") return val;
    if (t === "bigint") return String(val);
    if (t === "function") return undefined;
    if (depth > 6) return String(val);

    if (isBinaryBlob(val)) {
      var buf = await val.arrayBuffer();
      return {
        __binary__: true,
        fileName: val.name || "artifact.bin",
        mimeType: val.type || "application/octet-stream",
        size: val.size || buf.byteLength || 0,
        base64: arrayBufferToBase64(buf)
      };
    }

    if (Array.isArray(val)) {
      var arr = [];
      for (var i = 0; i < val.length; i++) {
        arr.push(await serializeAsync(val[i], depth + 1));
      }
      return arr;
    }

    if (val instanceof Date) {
      return val.toISOString();
    }

    // Check for EasyEDA primitive instance exposing getState_* methods
    var hasGetState = false;
    if (typeof val.getState_PrimitiveId === "function") {
      hasGetState = true;
    } else {
      var proto = Object.getPrototypeOf(val);
      if (proto && proto !== Object.prototype) {
        var pKeys = Object.getOwnPropertyNames(proto);
        for (var j = 0; j < pKeys.length; j++) {
          if (pKeys[j].indexOf("getState_") === 0) {
            hasGetState = true;
            break;
          }
        }
      }
    }

    if (hasGetState) {
      var stateObj = extractGetStateObject(val);
      var clean = {};
      var sKeys = Object.keys(stateObj);
      for (var m = 0; m < sKeys.length; m++) {
        var sk = sKeys[m];
        clean[sk] = await serializeAsync(stateObj[sk], depth + 1);
      }
      return clean;
    }

    var plain = {};
    var oKeys = Object.keys(val);
    for (var n = 0; n < oKeys.length; n++) {
      var ok = oKeys[n];
      if (ok.charAt(0) === "_") continue;
      var serialized = await serializeAsync(val[ok], depth + 1);
      if (serialized !== undefined) {
        plain[ok] = serialized;
      }
    }
    return plain;
  }

  function showToast(msg, msgType, timerSec) {
    var api = getEda();
    if (!api || !api.sys_Message || typeof api.sys_Message.showToastMessage !== "function") {
      return;
    }
    try {
      api.sys_Message.showToastMessage(msg, msgType || "info", timerSec || 3);
    } catch (_err) {
      // ignore toast errors
    }
  }

  function loadStoredWsUri() {
    var api = getEda();
    try {
      if (api && api.sys_Storage && typeof api.sys_Storage.getExtensionAllUserConfigs === "function") {
        var cfg = api.sys_Storage.getExtensionAllUserConfigs();
        if (cfg && typeof cfg.wsUri === "string" && cfg.wsUri.trim()) {
          return cfg.wsUri.trim();
        }
      }
    } catch (_err) {
      // ignore
    }
    return DEFAULT_WS_URI;
  }

  async function gatherEnvironmentSnapshot() {
    var api = getEda();
    var info = {
      clientId: state.clientId,
      wsUri: state.wsUri,
      connected: state.connected,
      env: {},
      project: null,
      activeDoc: null
    };
    if (!api) return info;

    try {
      if (api.sys_Environment) {
        info.env = {
          isWeb: typeof api.sys_Environment.isWeb === "function" ? api.sys_Environment.isWeb() : null,
          isClient: typeof api.sys_Environment.isClient === "function" ? api.sys_Environment.isClient() : null,
          isJLCEDAPro: typeof api.sys_Environment.isJLCEDAProEdition === "function" ? api.sys_Environment.isJLCEDAProEdition() : null,
          isEasyEDAPro: typeof api.sys_Environment.isEasyEDAProEdition === "function" ? api.sys_Environment.isEasyEDAProEdition() : null,
          version: typeof api.sys_Environment.getEditorCurrentVersion === "function" ? api.sys_Environment.getEditorCurrentVersion() : ""
        };
      }
    } catch (_err) {}

    try {
      if (api.dmt_Project && typeof api.dmt_Project.getCurrentProjectInfo === "function") {
        var proj = await api.dmt_Project.getCurrentProjectInfo();
        if (proj) {
          info.project = {
            uuid: proj.uuid,
            name: proj.friendlyName || proj.name || "",
            description: proj.description || ""
          };
        }
      }
    } catch (_err) {}

    try {
      if (api.dmt_SelectControl && typeof api.dmt_SelectControl.getCurrentDocumentInfo === "function") {
        var doc = await api.dmt_SelectControl.getCurrentDocumentInfo();
        if (doc) {
          info.activeDoc = await serializeAsync(doc);
        }
      }
    } catch (_err) {}

    return info;
  }

  function sendWsJson(payload) {
    var api = getEda();
    if (!api || !api.sys_WebSocket) return false;
    try {
      api.sys_WebSocket.send(WS_ID, JSON.stringify(payload));
      return true;
    } catch (err) {
      state.connected = false;
      state.lastError = err && err.message ? err.message : String(err);
      return false;
    }
  }

  async function resolveLibraryUuid(api, scopeOrUuid) {
    if (!api.lib_LibrariesList) return "";
    var scope = (scopeOrUuid || "personal").trim();
    if (scope === "personal") {
      return (await api.lib_LibrariesList.getPersonalLibraryUuid()) || "";
    }
    if (scope === "project") {
      return (await api.lib_LibrariesList.getProjectLibraryUuid()) || "";
    }
    if (scope === "system") {
      return (await api.lib_LibrariesList.getSystemLibraryUuid()) || "";
    }
    if (scope === "favorite") {
      return (await api.lib_LibrariesList.getFavoriteLibraryUuid()) || "";
    }
    return scope;
  }

  async function resolveDevice(api, params) {
    var lcscId = params.lcsc_id || params.lcscId || "";
    var deviceUuid = params.device_uuid || params.deviceUuid || "";
    var libraryUuid = params.library_uuid || params.libraryUuid || "";
    var query = params.query || params.keyword || "";

    if (deviceUuid) {
      var dev = await api.lib_Device.get(deviceUuid, libraryUuid || undefined);
      if (!dev) {
        throw new Error("Device not found for uuid: " + deviceUuid);
      }
      return dev;
    }

    if (lcscId) {
      var lcscItems = await api.lib_Device.getByLcscIds([String(lcscId).trim()], libraryUuid || undefined, true);
      if (!lcscItems || lcscItems.length === 0) {
        throw new Error("No EasyEDA Pro device found for LCSC ID: " + lcscId);
      }
      return lcscItems[0];
    }

    if (query) {
      var libId = libraryUuid ? await resolveLibraryUuid(api, libraryUuid) : undefined;
      var found = await api.lib_Device.search(String(query).trim(), libId || undefined, undefined, undefined, 10, 1);
      if (!found || found.length === 0) {
        throw new Error("No EasyEDA Pro device matched query: " + query);
      }
      return found[0];
    }

    throw new Error("Must provide lcsc_id, device_uuid, or query to resolve a component");
  }

  function makeOrthogonalPath(points) {
    // points: flat [x1, y1, x2, y2, ...]
    if (!Array.isArray(points) || points.length < 4) {
      return points;
    }
    var out = [Math.round(points[0]), Math.round(points[1])];
    for (var i = 2; i < points.length; i += 2) {
      var prevX = out[out.length - 2];
      var prevY = out[out.length - 1];
      var nextX = Math.round(points[i]);
      var nextY = Math.round(points[i + 1]);
      if (prevX !== nextX && prevY !== nextY) {
        out.push(nextX, prevY);
      }
      if (out[out.length - 2] !== nextX || out[out.length - 1] !== nextY) {
        out.push(nextX, nextY);
      }
    }
    return out;
  }

  async function ensureActivePcbDocument(api, createIfMissing) {
    var doc = api.dmt_SelectControl ? await api.dmt_SelectControl.getCurrentDocumentInfo() : null;
    if (doc && doc.documentType === 3) {
      return doc;
    }
    if (!api.dmt_Pcb) {
      throw new Error("dmt_Pcb API unavailable");
    }
    var pcbs = await api.dmt_Pcb.getAllPcbsInfo();
    var targetUuid = pcbs && pcbs.length > 0 ? pcbs[0].uuid : null;
    if (!targetUuid && createIfMissing !== false) {
      var boardInfo = api.dmt_Board ? await api.dmt_Board.getCurrentBoardInfo() : null;
      targetUuid = await api.dmt_Pcb.createPcb(boardInfo ? boardInfo.name : undefined);
    }
    if (!targetUuid) {
      throw new Error("No PCB document available in current project");
    }
    var tabId = await api.dmt_EditorControl.openDocument(targetUuid);
    if (tabId && api.dmt_EditorControl.waitForDocumentReady) {
      await api.dmt_EditorControl.waitForDocumentReady(tabId, 15000);
    }
    return await api.dmt_SelectControl.getCurrentDocumentInfo();
  }

  async function ensureActiveSchDocument(api) {
    var doc = api.dmt_SelectControl ? await api.dmt_SelectControl.getCurrentDocumentInfo() : null;
    if (doc && doc.documentType === 1) {
      return doc;
    }
    if (!api.dmt_Schematic) {
      throw new Error("dmt_Schematic API unavailable");
    }
    var pages = await api.dmt_Schematic.getAllSchematicPagesInfo();
    var pageUuid = pages && pages.length > 0 ? pages[0].uuid : null;
    if (!pageUuid) {
      var schs = await api.dmt_Schematic.getAllSchematicsInfo();
      var schUuid = schs && schs.length > 0 ? schs[0].uuid : await api.dmt_Schematic.createSchematic();
      if (schUuid) {
        pageUuid = await api.dmt_Schematic.createSchematicPage(schUuid);
      }
    }
    if (!pageUuid) {
      throw new Error("No schematic page available in current project");
    }
    var tabId = await api.dmt_EditorControl.openDocument(pageUuid);
    if (tabId && api.dmt_EditorControl.waitForDocumentReady) {
      await api.dmt_EditorControl.waitForDocumentReady(tabId, 15000);
    }
    return await api.dmt_SelectControl.getCurrentDocumentInfo();
  }

  function makePadShape(shapeStr, widthMil, heightMil, cornerRadiusMil) {
    var s = String(shapeStr || "RECT").toUpperCase();
    if (s === "CIRCLE" || s === "ROUND" || s === "ELLIPSE") {
      return ["ELLIPSE", widthMil, heightMil];
    }
    if (s === "OVAL" || s === "OBLONG") {
      return ["OVAL", widthMil, heightMil];
    }
    if (s === "NGON" || s === "POLYGON") {
      return ["NGON", widthMil, heightMil];
    }
    return ["RECT", widthMil, heightMil, cornerRadiusMil || 0];
  }

  function makePadHole(holeDiameterMil, holeShapeStr, slotLengthMil) {
    var d = Number(holeDiameterMil || 0);
    if (!d || d <= 0) return null;
    var hs = String(holeShapeStr || "ROUND").toUpperCase();
    if (hs === "SQUARE" || hs === "RECT") {
      return ["RECT", d];
    }
    if (hs === "SLOT") {
      return ["SLOT", d, Number(slotLengthMil || d * 2)];
    }
    return ["ROUND", d];
  }

  async function buildPinLookup(api) {
    var comps = await api.sch_PrimitiveComponent.getAll();
    var byDesignator = Object.create(null);
    for (var i = 0; i < comps.length; i++) {
      var c = comps[i];
      var cid = c.getState_PrimitiveId();
      var des = typeof c.getState_Designator === "function" ? c.getState_Designator() : "";
      var pins = await api.sch_PrimitiveComponent.getAllPinsByPrimitiveId(cid);
      var pinList = [];
      if (Array.isArray(pins)) {
        for (var j = 0; j < pins.length; j++) {
          var p = pins[j];
          pinList.push({
            primitiveId: typeof p.getState_PrimitiveId === "function" ? p.getState_PrimitiveId() : "",
            pinNumber: typeof p.getState_PinNumber === "function" ? String(p.getState_PinNumber()) : "",
            pinName: typeof p.getState_PinName === "function" ? String(p.getState_PinName()) : "",
            x: typeof p.getState_X === "function" ? p.getState_X() : 0,
            y: typeof p.getState_Y === "function" ? p.getState_Y() : 0
          });
        }
      }
      if (des) {
        byDesignator[String(des).toUpperCase()] = {
          primitiveId: cid,
          designator: des,
          pins: pinList
        };
      }
    }
    return byDesignator;
  }

  function findPinInComp(compEntry, pinKey) {
    var target = String(pinKey).trim().toUpperCase();
    for (var i = 0; i < compEntry.pins.length; i++) {
      var p = compEntry.pins[i];
      if (String(p.pinNumber).trim().toUpperCase() === target || String(p.pinName).trim().toUpperCase() === target) {
        return p;
      }
    }
    return null;
  }

  async function captureCurrentViewBinary(api, fallbackFormat) {
    if (api.dmt_EditorControl && typeof api.dmt_EditorControl.getCurrentRenderedAreaImage === "function") {
      try {
        var blob = await api.dmt_EditorControl.getCurrentRenderedAreaImage();
        if (blob && isBinaryBlob(blob) && blob.size > 0) {
          return await serializeAsync(blob);
        }
      } catch (_err) {
        // try fallback below
      }
    }
    var doc = api.dmt_SelectControl ? await api.dmt_SelectControl.getCurrentDocumentInfo() : null;
    if (doc && doc.documentType === 3 && api.pcb_ManufactureData && typeof api.pcb_ManufactureData.getPngFile === "function") {
      var pcbPng = await api.pcb_ManufactureData.getPngFile("pcb_view.png", 1600, 1200);
      if (pcbPng) return await serializeAsync(pcbPng);
    }
    if (doc && doc.documentType === 1 && api.sch_ManufactureData && typeof api.sch_ManufactureData.getPngFile === "function") {
      var schPng = await api.sch_ManufactureData.getPngFile("sch_view.png");
      if (schPng) return await serializeAsync(schPng);
    }
    if (fallbackFormat) return null;
    throw new Error("Could not capture current editor view image");
  }

  var ACTION_HANDLERS = {
    ping: async function () {
      return { ok: true, clientId: state.clientId, ts: Date.now() };
    },

    get_status: async function () {
      return await gatherEnvironmentSnapshot();
    },

    list_projects: async function (params) {
      var api = getEda();
      var uuids = await api.dmt_Project.getAllProjectsUuid(params.team_uuid || undefined, params.folder_uuid || undefined, params.workspace_uuid || undefined);
      var maxItems = Math.min(Number(params.limit || 30), uuids.length);
      var items = [];
      for (var i = 0; i < maxItems; i++) {
        var info = await api.dmt_Project.getProjectInfo(uuids[i]);
        if (info) items.push(await serializeAsync(info));
      }
      return { total: uuids.length, projects: items };
    },

    create_project: async function (params) {
      var api = getEda();
      var name = params.friendly_name || params.name;
      if (!name) throw new Error("friendly_name is required");
      var uuid = await api.dmt_Project.createProject(
        name,
        params.slug || undefined,
        params.team_uuid || undefined,
        params.folder_uuid || undefined,
        params.description || undefined
      );
      if (!uuid) throw new Error("createProject returned empty UUID");
      if (params.open_after !== false) {
        await api.dmt_Project.openProject(uuid);
        if (api.dmt_Project.waitForReady) {
          await api.dmt_Project.waitForReady(uuid, 15000);
        }
      }
      var info = await api.dmt_Project.getCurrentProjectInfo();
      return { projectUuid: uuid, project: await serializeAsync(info) };
    },

    open_project: async function (params) {
      var api = getEda();
      var ok = await api.dmt_Project.openProject(params.project_uuid);
      if (ok && api.dmt_Project.waitForReady) {
        await api.dmt_Project.waitForReady(params.project_uuid, 15000);
      }
      return { opened: Boolean(ok), project: await serializeAsync(await api.dmt_Project.getCurrentProjectInfo()) };
    },

    get_project_tree: async function () {
      var api = getEda();
      var project = await api.dmt_Project.getCurrentProjectInfo();
      var boards = api.dmt_Board ? await api.dmt_Board.getAllBoardsInfo() : [];
      var schematics = api.dmt_Schematic ? await api.dmt_Schematic.getAllSchematicsInfo() : [];
      var pages = api.dmt_Schematic ? await api.dmt_Schematic.getAllSchematicPagesInfo() : [];
      var pcbs = api.dmt_Pcb ? await api.dmt_Pcb.getAllPcbsInfo() : [];
      var activeDoc = api.dmt_SelectControl ? await api.dmt_SelectControl.getCurrentDocumentInfo() : null;
      return {
        project: await serializeAsync(project),
        boards: await serializeAsync(boards),
        schematics: await serializeAsync(schematics),
        schematicPages: await serializeAsync(pages),
        pcbs: await serializeAsync(pcbs),
        activeDoc: await serializeAsync(activeDoc)
      };
    },

    open_document: async function (params) {
      var api = getEda();
      var uuid = params.document_uuid || "";
      if (!uuid && params.doc_type) {
        var dt = String(params.doc_type).toLowerCase();
        if (dt === "pcb") {
          var doc = await ensureActivePcbDocument(api, false);
          return { activeDoc: await serializeAsync(doc) };
        }
        if (dt === "sch" || dt === "schematic") {
          var sdoc = await ensureActiveSchDocument(api);
          return { activeDoc: await serializeAsync(sdoc) };
        }
        if (dt === "pcb_3d") {
          var tab3d = await api.dmt_EditorControl.openPcb3DPreview();
          return { tabId: tab3d };
        }
        if (dt === "pcb_2d") {
          var tab2d = await api.dmt_EditorControl.openPcb2DPreview();
          return { tabId: tab2d };
        }
      }
      if (!uuid) throw new Error("document_uuid or doc_type is required");
      var tabId = await api.dmt_EditorControl.openDocument(uuid);
      if (tabId && api.dmt_EditorControl.waitForDocumentReady) {
        await api.dmt_EditorControl.waitForDocumentReady(tabId, 15000);
      }
      return { tabId: tabId, activeDoc: await serializeAsync(await api.dmt_SelectControl.getCurrentDocumentInfo()) };
    },

    save_document: async function (params) {
      var api = getEda();
      var target = (params.target || "active").toLowerCase();
      var saved = {};
      if (target === "sch" || target === "all") {
        if (api.sch_Document) saved.sch = await api.sch_Document.save();
      }
      if (target === "pcb" || target === "all") {
        if (api.pcb_Document) saved.pcb = await api.pcb_Document.save();
      }
      if (target === "active") {
        var doc = await api.dmt_SelectControl.getCurrentDocumentInfo();
        if (doc && doc.documentType === 3) {
          saved.pcb = await api.pcb_Document.save();
        } else if (doc && doc.documentType === 1) {
          saved.sch = await api.sch_Document.save();
        }
      }
      return saved;
    },

    list_libraries: async function () {
      var api = getEda();
      var libs = await api.lib_LibrariesList.getAllLibrariesList();
      return {
        systemLibraryUuid: await api.lib_LibrariesList.getSystemLibraryUuid(),
        personalLibraryUuid: await api.lib_LibrariesList.getPersonalLibraryUuid(),
        projectLibraryUuid: await api.lib_LibrariesList.getProjectLibraryUuid(),
        favoriteLibraryUuid: await api.lib_LibrariesList.getFavoriteLibraryUuid(),
        libraries: await serializeAsync(libs)
      };
    },

    search_devices: async function (params) {
      var api = getEda();
      var lcscIds = params.lcsc_ids || [];
      if (Array.isArray(lcscIds) && lcscIds.length > 0) {
        var byLcsc = await api.lib_Device.getByLcscIds(lcscIds, params.library_uuid || undefined, true);
        return { count: byLcsc.length, devices: await serializeAsync(byLcsc) };
      }
      var query = params.query || "";
      if (!query) throw new Error("Provide query or lcsc_ids");
      var libUuid = params.library_uuid ? await resolveLibraryUuid(api, params.library_uuid) : undefined;
      var list = await api.lib_Device.search(
        query,
        libUuid || undefined,
        undefined,
        undefined,
        Number(params.limit || 20),
        Number(params.page || 1)
      );
      return { count: list.length, devices: await serializeAsync(list) };
    },

    create_symbol: async function (params) {
      var api = getEda();
      var libUuid = await resolveLibraryUuid(api, params.library || "personal");
      var name = params.name;
      if (!name) throw new Error("Symbol name is required");

      var symbolUuid = await api.lib_Symbol.create(
        libUuid,
        name,
        undefined,
        2, // ELIB_SymbolType.COMPONENT
        params.description || ""
      );
      if (!symbolUuid) throw new Error("Failed to create symbol");

      var tabId = await api.lib_Symbol.openInEditor(symbolUuid, libUuid);
      if (tabId && api.dmt_EditorControl.waitForDocumentReady) {
        await api.dmt_EditorControl.waitForDocumentReady(tabId, 15000);
      }

      var createdPins = [];
      if (params.wizard && params.wizard.type) {
        await api.lib_Symbol.generateSymbolByWizard(params.wizard);
      } else {
        var bodyW = Number(params.body_width || 100);
        var bodyH = Number(params.body_height || 120);
        var pins = Array.isArray(params.pins) ? params.pins : [];
        if (!params.body_height && pins.length > 0) {
          var leftCount = 0;
          var rightCount = 0;
          for (var c = 0; c < pins.length; c++) {
            var side = String(pins[c].side || "left").toLowerCase();
            if (side === "right") rightCount++;
            else if (side === "left") leftCount++;
          }
          var maxRows = Math.max(leftCount, rightCount, 2);
          bodyH = Math.max(60, (maxRows + 1) * 20);
        }

        var topLeftX = -Math.round(bodyW / 2);
        var topLeftY = -Math.round(bodyH / 2);
        await api.sch_PrimitiveRectangle.create(topLeftX, topLeftY, bodyW, bodyH, 0, 0);

        var pinLen = Number(params.pin_length || 20);
        var leftIdx = 0;
        var rightIdx = 0;
        for (var i = 0; i < pins.length; i++) {
          var p = pins[i];
          var px = p.x;
          var py = p.y;
          var rot = p.rotation;
          if (px === undefined || py === undefined) {
            var pSide = String(p.side || "left").toLowerCase();
            if (pSide === "right") {
              px = Math.round(bodyW / 2) + pinLen;
              py = topLeftY + 20 + rightIdx * 20;
              rot = rot !== undefined ? rot : 0;
              rightIdx++;
            } else {
              px = -Math.round(bodyW / 2) - pinLen;
              py = topLeftY + 20 + leftIdx * 20;
              rot = rot !== undefined ? rot : 180;
              leftIdx++;
            }
          }
          var createdPin = await api.sch_PrimitivePin.create(
            px,
            py,
            String(p.number),
            p.name !== undefined ? String(p.name) : String(p.number),
            rot !== undefined ? Number(rot) : 180,
            p.length !== undefined ? Number(p.length) : pinLen,
            null,
            resolvePinShape(p.shape),
            resolvePinType(p.type)
          );
          if (createdPin) createdPins.push(await serializeAsync(createdPin));
        }
      }

      if (api.sch_Document && typeof api.sch_Document.save === "function") {
        await api.sch_Document.save();
      }
      var symItem = await api.lib_Symbol.get(symbolUuid, libUuid);
      return {
        symbolUuid: symbolUuid,
        libraryUuid: libUuid,
        pinCount: createdPins.length,
        pins: createdPins,
        symbol: await serializeAsync(symItem)
      };
    },

    create_footprint: async function (params) {
      var api = getEda();
      var libUuid = await resolveLibraryUuid(api, params.library || "personal");
      var name = params.name;
      if (!name) throw new Error("Footprint name is required");

      var fpUuid = await api.lib_Footprint.create(
        libUuid,
        name,
        undefined,
        params.description || ""
      );
      if (!fpUuid) throw new Error("Failed to create footprint");

      var tabId = await api.lib_Footprint.openInEditor(fpUuid, libUuid);
      if (tabId && api.dmt_EditorControl.waitForDocumentReady) {
        await api.dmt_EditorControl.waitForDocumentReady(tabId, 15000);
      }

      var createdPads = [];
      if (params.wizard && params.wizard.type) {
        await api.lib_Footprint.generateFootprintByWizard(params.wizard);
      } else {
        var pads = Array.isArray(params.pads) ? params.pads : [];
        for (var i = 0; i < pads.length; i++) {
          var pad = pads[i];
          var layerId = pad.layer !== undefined
            ? resolveLayer(pad.layer)
            : (pad.hole_diameter_mm && Number(pad.hole_diameter_mm) > 0 ? 12 : 1);
          var wMil = mmToMil(pad.width_mm || 1.0);
          var hMil = mmToMil(pad.height_mm || pad.width_mm || 1.0);
          var padShape = makePadShape(pad.shape || "RECT", wMil, hMil, mmToMil(pad.corner_radius_mm || 0));
          var holeSpec = makePadHole(
            pad.hole_diameter_mm ? mmToMil(pad.hole_diameter_mm) : 0,
            pad.hole_shape || "ROUND",
            pad.slot_length_mm ? mmToMil(pad.slot_length_mm) : 0
          );
          var created = await api.pcb_PrimitivePad.create(
            layerId,
            String(pad.number),
            mmToMil(pad.x_mm || 0),
            mmToMil(pad.y_mm || 0),
            Number(pad.rotation || 0),
            padShape,
            "",
            holeSpec
          );
          if (created) createdPads.push(await serializeAsync(created));
        }

        // Optional silkscreen courtyard rectangle in mm
        if (params.courtyard_width_mm && params.courtyard_height_mm) {
          var hw = mmToMil(Number(params.courtyard_width_mm) / 2);
          var hh = mmToMil(Number(params.courtyard_height_mm) / 2);
          var sw = mmToMil(params.silk_line_width_mm || 0.15);
          var pts = [[-hw, -hh, hw, -hh], [hw, -hh, hw, hh], [hw, hh, -hw, hh], [-hw, hh, -hw, -hh]];
          for (var s = 0; s < pts.length; s++) {
            await api.pcb_PrimitiveLine.create("", 3, pts[s][0], pts[s][1], pts[s][2], pts[s][3], sw, false);
          }
        }
      }

      if (api.pcb_Document && typeof api.pcb_Document.save === "function") {
        await api.pcb_Document.save();
      }
      var fpItem = await api.lib_Footprint.get(fpUuid, libUuid);
      return {
        footprintUuid: fpUuid,
        libraryUuid: libUuid,
        padCount: createdPads.length,
        pads: createdPads,
        footprint: await serializeAsync(fpItem)
      };
    },

    create_device: async function (params) {
      var api = getEda();
      var libUuid = await resolveLibraryUuid(api, params.library || "personal");
      var name = params.name;
      if (!name) throw new Error("Device name is required");

      var association = {};
      if (params.symbol_uuid) {
        association.symbol = {
          uuid: params.symbol_uuid,
          libraryUuid: params.symbol_library_uuid || libUuid
        };
      }
      if (params.footprint_uuid) {
        association.footprint = {
          uuid: params.footprint_uuid,
          libraryUuid: params.footprint_library_uuid || libUuid
        };
      }

      var property = {};
      if (params.designator_prefix) property.designator = params.designator_prefix;
      if (params.manufacturer) property.manufacturer = params.manufacturer;
      if (params.manufacturer_part) property.manufacturerId = params.manufacturer_part;
      if (params.supplier_part) property.supplierId = params.supplier_part;
      if (params.value) property.otherProperty = { Value: params.value };

      var devUuid = await api.lib_Device.create(
        libUuid,
        name,
        undefined,
        association,
        params.description || "",
        Object.keys(property).length ? property : undefined
      );
      if (!devUuid) throw new Error("Failed to create device");
      var devItem = await api.lib_Device.get(devUuid, libUuid);
      return { deviceUuid: devUuid, libraryUuid: libUuid, device: await serializeAsync(devItem) };
    },

    design_component: async function (params) {
      var symRes = await ACTION_HANDLERS.create_symbol({
        library: params.library || "personal",
        name: params.symbol_name || params.name + "_SYM",
        description: params.description || "",
        body_width: params.body_width,
        body_height: params.body_height,
        pin_length: params.pin_length,
        pins: params.pins || [],
        wizard: params.symbol_wizard || undefined
      });
      var fpRes = await ACTION_HANDLERS.create_footprint({
        library: params.library || "personal",
        name: params.footprint_name || params.name + "_FP",
        description: params.description || "",
        pads: params.pads || [],
        courtyard_width_mm: params.courtyard_width_mm,
        courtyard_height_mm: params.courtyard_height_mm,
        wizard: params.footprint_wizard || undefined
      });
      var devRes = await ACTION_HANDLERS.create_device({
        library: params.library || "personal",
        name: params.name,
        description: params.description || "",
        symbol_uuid: symRes.symbolUuid,
        symbol_library_uuid: symRes.libraryUuid,
        footprint_uuid: fpRes.footprintUuid,
        footprint_library_uuid: fpRes.libraryUuid,
        designator_prefix: params.designator_prefix || "U?",
        manufacturer: params.manufacturer,
        manufacturer_part: params.manufacturer_part,
        value: params.value
      });
      return {
        symbol: symRes,
        footprint: fpRes,
        device: devRes
      };
    },

    sch_place_component: async function (params) {
      var api = getEda();
      await ensureActiveSchDocument(api);
      var dev = await resolveDevice(api, params);
      var placed = await api.sch_PrimitiveComponent.create(
        dev,
        Number(params.x || 0),
        Number(params.y || 0),
        params.sub_part_name || undefined,
        Number(params.rotation || 0),
        Boolean(params.mirror),
        params.add_into_bom !== false,
        params.add_into_pcb !== false
      );
      if (!placed) throw new Error("sch_PrimitiveComponent.create returned undefined");

      var pid = placed.getState_PrimitiveId();
      var modifyOpts = {};
      if (params.designator) modifyOpts.designator = params.designator;
      if (params.name || params.value) modifyOpts.name = params.name || params.value;
      if (Object.keys(modifyOpts).length > 0) {
        placed = (await api.sch_PrimitiveComponent.modify(pid, modifyOpts)) || placed;
      }

      var pins = await api.sch_PrimitiveComponent.getAllPinsByPrimitiveId(pid);
      return {
        primitiveId: pid,
        component: await serializeAsync(placed),
        pins: await serializeAsync(pins || [])
      };
    },

    sch_place_netflag: async function (params) {
      var api = getEda();
      await ensureActiveSchDocument(api);
      var kind = String(params.kind || "net_flag").toLowerCase();
      var created;
      if (kind === "net_port" || kind === "port") {
        created = await api.sch_PrimitiveComponent.createNetPort(
          params.direction || "BI",
          params.net,
          Number(params.x || 0),
          Number(params.y || 0),
          Number(params.rotation || 0),
          Boolean(params.mirror)
        );
      } else {
        created = await api.sch_PrimitiveComponent.createNetFlag(
          params.identification || "Power",
          params.net,
          Number(params.x || 0),
          Number(params.y || 0),
          Number(params.rotation || 0),
          Boolean(params.mirror)
        );
      }
      if (!created) throw new Error("Failed to place net flag/port for net: " + params.net);
      return { primitive: await serializeAsync(created) };
    },

    sch_draw_wire: async function (params) {
      var api = getEda();
      await ensureActiveSchDocument(api);
      var points = params.points;
      if (!Array.isArray(points) || points.length < 4) {
        throw new Error("points must be an array [x1, y1, x2, y2, ...] with at least 4 numbers");
      }
      var ortho = params.orthogonal === false ? points : makeOrthogonalPath(points);
      var wire = await api.sch_PrimitiveWire.create(
        ortho,
        params.net || undefined,
        params.color || null,
        params.line_width || null
      );
      if (!wire) throw new Error("sch_PrimitiveWire.create failed");
      return { points: ortho, wire: await serializeAsync(wire) };
    },

    sch_connect_pins: async function (params) {
      var api = getEda();
      await ensureActiveSchDocument(api);
      var lookup = await buildPinLookup(api);
      var fromComp = lookup[String(params.from_designator).toUpperCase()];
      var toComp = lookup[String(params.to_designator).toUpperCase()];
      if (!fromComp) throw new Error("Component not found: " + params.from_designator);
      if (!toComp) throw new Error("Component not found: " + params.to_designator);
      var fromPin = findPinInComp(fromComp, params.from_pin);
      var toPin = findPinInComp(toComp, params.to_pin);
      if (!fromPin) throw new Error("Pin not found: " + params.from_designator + "." + params.from_pin);
      if (!toPin) throw new Error("Pin not found: " + params.to_designator + "." + params.to_pin);

      if (params.mode === "net_port" && params.net) {
        var p1 = await api.sch_PrimitiveComponent.createNetPort("BI", params.net, fromPin.x, fromPin.y, 0, false);
        var p2 = await api.sch_PrimitiveComponent.createNetPort("BI", params.net, toPin.x, toPin.y, 0, false);
        return { mode: "net_port", net: params.net, ports: await serializeAsync([p1, p2]) };
      }

      var ortho = makeOrthogonalPath([fromPin.x, fromPin.y, toPin.x, toPin.y]);
      var wire = await api.sch_PrimitiveWire.create(ortho, params.net || undefined);
      if (!wire) throw new Error("Failed to wire pins " + params.from_designator + "." + params.from_pin + " -> " + params.to_designator + "." + params.to_pin);
      return { mode: "wire", points: ortho, wire: await serializeAsync(wire) };
    },

    sch_list_components: async function () {
      var api = getEda();
      await ensureActiveSchDocument(api);
      var comps = await api.sch_PrimitiveComponent.getAll();
      var out = [];
      for (var i = 0; i < comps.length; i++) {
        var c = comps[i];
        var item = await serializeAsync(c);
        var pid = c.getState_PrimitiveId();
        var pins = await api.sch_PrimitiveComponent.getAllPinsByPrimitiveId(pid);
        item.pins = await serializeAsync(pins || []);
        out.push(item);
      }
      return { count: out.length, components: out };
    },

    sch_connect_to_net: async function (params) {
      var api = getEda();
      await ensureActiveSchDocument(api);
      var lookup = await buildPinLookup(api);
      var comp = lookup[String(params.designator || "").toUpperCase()];
      if (!comp) throw new Error("Component not found: " + params.designator);
      var pin = findPinInComp(comp, params.pin);
      if (!pin) throw new Error("Pin not found: " + params.designator + "." + params.pin);

      var stubDx = Number(params.stub_dx || 0);
      var stubDy = Number(params.stub_dy || 0);
      var endX = pin.x + stubDx;
      var endY = pin.y + stubDy;
      var netName = String(params.net || "").trim();
      if (!netName) throw new Error("net is required");

      var stubWire = null;
      if (stubDx !== 0 || stubDy !== 0) {
        var ortho = makeOrthogonalPath([pin.x, pin.y, endX, endY]);
        stubWire = await api.sch_PrimitiveWire.create(ortho, netName);
      }

      var kind = String(params.kind || "net_port").toLowerCase();
      var rotation = params.rotation !== undefined ? Number(params.rotation) : 0;
      var mirror = Boolean(params.mirror);
      var flagObj;
      if (kind === "power") {
        flagObj = await api.sch_PrimitiveComponent.createNetFlag("Power", netName, endX, endY, rotation, mirror);
      } else if (kind === "ground" || kind === "gnd") {
        flagObj = await api.sch_PrimitiveComponent.createNetFlag("Ground", netName, endX, endY, rotation, mirror);
      } else if (kind === "analog_ground") {
        flagObj = await api.sch_PrimitiveComponent.createNetFlag("AnalogGround", netName, endX, endY, rotation, mirror);
      } else {
        flagObj = await api.sch_PrimitiveComponent.createNetPort(params.direction || "BI", netName, endX, endY, rotation, mirror);
      }
      if (!flagObj) throw new Error("Failed to place net symbol for " + params.designator + "." + params.pin + " -> " + netName);
      return {
        designator: comp.designator,
        pin: pin.pinNumber,
        net: netName,
        kind: kind,
        wire: stubWire ? await serializeAsync(stubWire) : null,
        flag: await serializeAsync(flagObj)
      };
    },

    sch_build_circuit: async function (params) {
      var api = getEda();
      await ensureActiveSchDocument(api);
      var placed = [];
      var components = Array.isArray(params.components) ? params.components : [];
      for (var i = 0; i < components.length; i++) {
        var c = components[i];
        var res = await ACTION_HANDLERS.sch_place_component(c);
        placed.push(res);
      }

      var netflags = [];
      var flags = Array.isArray(params.netflags) ? params.netflags : [];
      for (var f = 0; f < flags.length; f++) {
        netflags.push(await ACTION_HANDLERS.sch_place_netflag(flags[f]));
      }

      var netConnections = [];
      var ncs = Array.isArray(params.net_connections) ? params.net_connections : [];
      for (var nc = 0; nc < ncs.length; nc++) {
        netConnections.push(await ACTION_HANDLERS.sch_connect_to_net(ncs[nc]));
      }

      var connections = [];
      var conns = Array.isArray(params.connections) ? params.connections : [];
      for (var k = 0; k < conns.length; k++) {
        connections.push(await ACTION_HANDLERS.sch_connect_pins(conns[k]));
      }

      var wires = [];
      var rawWires = Array.isArray(params.wires) ? params.wires : [];
      for (var w = 0; w < rawWires.length; w++) {
        wires.push(await ACTION_HANDLERS.sch_draw_wire(rawWires[w]));
      }

      if (params.auto_layout && api.sch_Document && typeof api.sch_Document.autoLayout === "function") {
        await api.sch_Document.autoLayout();
      }
      if (params.save !== false && api.sch_Document && typeof api.sch_Document.save === "function") {
        await api.sch_Document.save();
      }
      var erc = null;
      if (params.run_erc !== false && api.sch_Drc && typeof api.sch_Drc.check === "function") {
        erc = await api.sch_Drc.check(false, false, true);
      }
      return {
        placedCount: placed.length,
        netflagCount: netflags.length,
        netConnectionCount: netConnections.length,
        connectionCount: connections.length,
        wireCount: wires.length,
        ercErrors: await serializeAsync(erc)
      };
    },

    sch_run_drc: async function (params) {
      var api = getEda();
      await ensureActiveSchDocument(api);
      var errors = await api.sch_Drc.check(Boolean(params.strict), false, true);
      var netlist = null;
      if (params.include_netlist !== false && api.sch_Netlist && typeof api.sch_Netlist.getNetlist === "function") {
        netlist = await api.sch_Netlist.getNetlist();
      }
      return {
        passed: !errors || errors.length === 0,
        errorCount: errors ? errors.length : 0,
        errors: await serializeAsync(errors || []),
        netlist: netlist
      };
    },

    pcb_import_changes: async function () {
      var api = getEda();
      if (api.sch_Document && typeof api.sch_Document.save === "function") {
        try { await api.sch_Document.save(); } catch (_err) {}
      }
      await ensureActivePcbDocument(api, true);
      var ok = await api.pcb_Document.importChanges();
      return { imported: Boolean(ok) };
    },

    pcb_set_board_outline: async function (params) {
      var api = getEda();
      await ensureActivePcbDocument(api, true);
      if (params.copper_layers && api.pcb_Layer && typeof api.pcb_Layer.setTheNumberOfCopperLayers === "function") {
        await api.pcb_Layer.setTheNumberOfCopperLayers(Number(params.copper_layers));
      }

      if (params.clear_existing !== false) {
        var existing = await api.pcb_PrimitivePolyline.getAll(undefined, 11);
        if (existing && existing.length > 0) {
          await api.pcb_PrimitivePolyline.delete(existing);
        }
      }

      var xMil = mmToMil(params.origin_x_mm || 0);
      var yMil = mmToMil(params.origin_y_mm || 0);
      var wMil = mmToMil(params.width_mm);
      var hMil = mmToMil(params.height_mm);
      var rMil = mmToMil(params.corner_radius_mm || 0);
      var lwMil = mmToMil(params.line_width_mm || 0.2);

      var poly = api.pcb_MathPolygon.createPolygon(["R", xMil, yMil, wMil, hMil, 0, rMil]);
      if (!poly) throw new Error("Failed to create board outline polygon");
      var outline = await api.pcb_PrimitivePolyline.create("", 11, poly, lwMil, false);
      if (api.pcb_Document.zoomToBoardOutline) {
        try { await api.pcb_Document.zoomToBoardOutline(); } catch (_err) {}
      }
      return {
        widthMm: params.width_mm,
        heightMm: params.height_mm,
        outline: await serializeAsync(outline)
      };
    },

    pcb_list_components: async function () {
      var api = getEda();
      await ensureActivePcbDocument(api, false);
      var comps = await api.pcb_PrimitiveComponent.getAll();
      var out = [];
      for (var i = 0; i < comps.length; i++) {
        var c = comps[i];
        var item = await serializeAsync(c);
        if (item.x !== undefined) item.x_mm = milToMm(item.x);
        if (item.y !== undefined) item.y_mm = milToMm(item.y);
        out.push(item);
      }
      return { count: out.length, components: out };
    },

    pcb_move_component: async function (params) {
      var api = getEda();
      await ensureActivePcbDocument(api, false);
      var comps = await api.pcb_PrimitiveComponent.getAll();
      var target = null;
      var targetDes = params.designator ? String(params.designator).toUpperCase() : "";
      for (var i = 0; i < comps.length; i++) {
        var c = comps[i];
        var pid = c.getState_PrimitiveId();
        var des = typeof c.getState_Designator === "function" ? String(c.getState_Designator()).toUpperCase() : "";
        if ((params.primitive_id && pid === params.primitive_id) || (targetDes && des === targetDes)) {
          target = c;
          break;
        }
      }
      if (!target) throw new Error("PCB component not found: " + (params.designator || params.primitive_id));
      var opts = {
        x: mmToMil(params.x_mm),
        y: mmToMil(params.y_mm)
      };
      if (params.rotation !== undefined && params.rotation !== null) opts.rotation = Number(params.rotation);
      if (params.layer) opts.layer = resolveLayer(params.layer);
      if (params.lock !== undefined) opts.primitiveLock = Boolean(params.lock);

      var updated = await api.pcb_PrimitiveComponent.modify(target.getState_PrimitiveId(), opts);
      var res = await serializeAsync(updated || target);
      if (res.x !== undefined) res.x_mm = milToMm(res.x);
      if (res.y !== undefined) res.y_mm = milToMm(res.y);
      return { component: res };
    },

    pcb_add_track_or_via: async function (params) {
      var api = getEda();
      await ensureActivePcbDocument(api, false);
      var kind = String(params.kind || "track").toLowerCase();
      if (kind === "via") {
        var via = await api.pcb_PrimitiveVia.create(
          params.net || "",
          mmToMil(params.x_mm),
          mmToMil(params.y_mm),
          mmToMil(params.hole_diameter_mm || 0.3),
          mmToMil(params.diameter_mm || 0.6),
          undefined,
          null,
          null,
          Boolean(params.lock)
        );
        return { kind: "via", primitive: await serializeAsync(via) };
      }
      var line = await api.pcb_PrimitiveLine.create(
        params.net || "",
        resolveLayer(params.layer || "top"),
        mmToMil(params.start_x_mm),
        mmToMil(params.start_y_mm),
        mmToMil(params.end_x_mm),
        mmToMil(params.end_y_mm),
        mmToMil(params.width_mm || 0.25),
        Boolean(params.lock)
      );
      return { kind: "track", primitive: await serializeAsync(line) };
    },

    pcb_add_copper_pour: async function (params) {
      var api = getEda();
      await ensureActivePcbDocument(api, false);
      var xMil = mmToMil(params.origin_x_mm || 0);
      var yMil = mmToMil(params.origin_y_mm || 0);
      var wMil = mmToMil(params.width_mm);
      var hMil = mmToMil(params.height_mm);
      var poly = api.pcb_MathPolygon.createPolygon(["R", xMil, yMil, wMil, hMil, 0, 0]);
      if (!poly) throw new Error("Failed to build copper pour polygon");
      var pour = await api.pcb_PrimitivePour.create(
        params.net || "GND",
        resolveLayer(params.layer || "bottom"),
        poly,
        params.fill_method || "solid",
        Boolean(params.preserve_silos),
        params.name || undefined,
        params.priority !== undefined ? Number(params.priority) : undefined
      );
      var rebuilt = [];
      if (params.rebuild !== false && api.pcb_PrimitivePour.rebuildAllCopperRegions) {
        rebuilt = await api.pcb_PrimitivePour.rebuildAllCopperRegions();
      }
      return {
        pour: await serializeAsync(pour),
        rebuiltCount: Array.isArray(rebuilt) ? rebuilt.length : 0
      };
    },

    pcb_auto_layout_and_route: async function (params) {
      var api = getEda();
      await ensureActivePcbDocument(api, false);
      var layoutRes = null;
      var routeRes = null;
      if (params.run_auto_layout !== false && api.pcb_Document.autoLayout) {
        try {
          layoutRes = await api.pcb_Document.autoLayout();
        } catch (err) {
          layoutRes = { fallback: true, error: err && err.message ? err.message : String(err) };
        }
      }
      if (params.run_auto_route !== false && api.pcb_Document.autoRouting) {
        var routeProps = {};
        if (params.corner_style) routeProps.cornerStyle = params.corner_style;
        if (params.optimization) routeProps.optimization = params.optimization;
        routeRes = await api.pcb_Document.autoRouting(Object.keys(routeProps).length ? routeProps : undefined);
      }
      var ratlines = api.pcb_Document.getRatlines ? await api.pcb_Document.getRatlines({ pageSize: 100, pageIndex: 1 }) : null;
      var drcErrors = api.pcb_Drc ? await api.pcb_Drc.check(Boolean(params.strict_drc), false, true) : [];
      return {
        autoLayout: await serializeAsync(layoutRes),
        autoRouting: await serializeAsync(routeRes),
        remainingRatlines: ratlines ? ratlines.total : null,
        drcPassed: !drcErrors || drcErrors.length === 0,
        drcErrorCount: drcErrors ? drcErrors.length : 0,
        drcErrors: await serializeAsync(drcErrors || [])
      };
    },

    pcb_one_step_complete: async function (params) {
      var api = getEda();
      var summary = { steps: [] };

      // 1. Save schematic & run ERC if schematic exists
      try {
        if (api.sch_Document && typeof api.sch_Document.save === "function") {
          await api.sch_Document.save();
          summary.steps.push("sch_saved");
        }
      } catch (_err) {}

      // 2. Ensure PCB document and import changes from schematic
      await ensureActivePcbDocument(api, true);
      if (params.import_changes !== false) {
        var imported = await api.pcb_Document.importChanges();
        summary.imported = Boolean(imported);
        summary.steps.push("import_changes");
      }

      // 3. Configure layers and board outline
      var bw = Number(params.width_mm || 50);
      var bh = Number(params.height_mm || 40);
      var ox = Number(params.origin_x_mm || 0);
      var oy = Number(params.origin_y_mm || 0);
      await ACTION_HANDLERS.pcb_set_board_outline({
        origin_x_mm: ox,
        origin_y_mm: oy,
        width_mm: bw,
        height_mm: bh,
        corner_radius_mm: Number(params.corner_radius_mm || 1.5),
        copper_layers: Number(params.copper_layers || 2),
        clear_existing: true
      });
      summary.steps.push("board_outline");

      // 4. Auto-layout with deterministic grid placement fallback
      var layoutOk = false;
      if (params.run_auto_layout !== false && api.pcb_Document.autoLayout) {
        try {
          summary.autoLayout = await serializeAsync(await api.pcb_Document.autoLayout());
          layoutOk = true;
        } catch (err) {
          summary.autoLayoutError = err && err.message ? err.message : String(err);
        }
      }
      if (!layoutOk) {
        var comps = await api.pcb_PrimitiveComponent.getAll();
        var cols = Math.max(1, Math.ceil(Math.sqrt(comps.length || 1)));
        var marginX = 6;
        var marginY = 6;
        var stepX = Math.max(8, (bw - marginX * 2) / cols);
        var rows = Math.max(1, Math.ceil((comps.length || 1) / cols));
        var stepY = Math.max(8, (bh - marginY * 2) / rows);
        for (var i = 0; i < comps.length; i++) {
          var col = i % cols;
          var row = Math.floor(i / cols);
          var cx = ox + marginX + col * stepX;
          var cy = oy + marginY + row * stepY;
          await api.pcb_PrimitiveComponent.modify(comps[i].getState_PrimitiveId(), {
            x: mmToMil(cx),
            y: mmToMil(cy)
          });
        }
        summary.gridFallbackPlaced = comps.length;
      }
      summary.steps.push("layout");

      // 5. Auto-routing
      if (params.run_auto_route !== false && api.pcb_Document.autoRouting) {
        try {
          summary.autoRouting = await serializeAsync(await api.pcb_Document.autoRouting());
          summary.steps.push("auto_route");
        } catch (err) {
          summary.autoRoutingError = err && err.message ? err.message : String(err);
        }
      }

      // 6. Optional copper pour (default GND on bottom layer)
      if (params.copper_pour_net) {
        summary.copperPour = await ACTION_HANDLERS.pcb_add_copper_pour({
          net: params.copper_pour_net,
          layer: params.copper_pour_layer || "bottom",
          origin_x_mm: ox,
          origin_y_mm: oy,
          width_mm: bw,
          height_mm: bh,
          rebuild: true
        });
        summary.steps.push("copper_pour");
      }

      // 7. DRC + Ratlines + Save + Zoom + Capture view
      var ratlines = api.pcb_Document.getRatlines ? await api.pcb_Document.getRatlines({ pageSize: 100, pageIndex: 1 }) : null;
      var drcErrors = api.pcb_Drc ? await api.pcb_Drc.check(Boolean(params.strict_drc), false, true) : [];
      summary.remainingRatlines = ratlines ? ratlines.total : null;
      summary.drcPassed = !drcErrors || drcErrors.length === 0;
      summary.drcErrorCount = drcErrors ? drcErrors.length : 0;
      summary.drcErrors = await serializeAsync(drcErrors || []);

      if (api.pcb_Document.save) await api.pcb_Document.save();
      if (api.pcb_Document.zoomToBoardOutline) {
        try { await api.pcb_Document.zoomToBoardOutline(); } catch (_err) {}
      }
      summary.steps.push("drc_and_save");

      if (params.capture_view !== false) {
        summary.image = await captureCurrentViewBinary(api, true);
        if (summary.image) summary.steps.push("capture_view");
      }

      return summary;
    },

    capture_view: async function (params) {
      var api = getEda();
      if (params && params.doc_type) {
        var dt = String(params.doc_type).toLowerCase();
        if (dt === "pcb") await ensureActivePcbDocument(api, false);
        else if (dt === "sch") await ensureActiveSchDocument(api);
      }
      if (params && params.zoom_fit && api.dmt_EditorControl && api.dmt_EditorControl.zoomToAllPrimitives) {
        try { await api.dmt_EditorControl.zoomToAllPrimitives(); } catch (_err) {}
      }
      var img = await captureCurrentViewBinary(api, false);
      return { image: img };
    },

    export_manufacture: async function (params) {
      var api = getEda();
      var what = Array.isArray(params.formats) && params.formats.length > 0
        ? params.formats
        : ["gerber", "bom", "cpl"];
      var prefix = params.file_prefix || "board";
      var files = [];
      var errors = [];
      var orderUrls = {};

      for (var i = 0; i < what.length; i++) {
        var fmt = String(what[i]).toLowerCase();
        var fileObj = null;
        try {
          if ((fmt === "epro" || fmt === "epro2") && api.sys_FileManager && typeof api.sys_FileManager.getProjectFile === "function") {
            fileObj = await api.sys_FileManager.getProjectFile(prefix + "." + fmt, undefined, fmt);
          } else if (fmt === "sch_pdf" && api.sch_ManufactureData) {
            await ensureActiveSchDocument(api);
            fileObj = await api.sch_ManufactureData.getPdfFile(prefix + "_sch.pdf", undefined, "All Schematic");
          } else if (fmt === "sch_svg" && api.sch_ManufactureData) {
            await ensureActiveSchDocument(api);
            fileObj = await api.sch_ManufactureData.getSvgFile(prefix + "_sch.svg");
          } else if (fmt === "sch_png" && api.sch_ManufactureData) {
            await ensureActiveSchDocument(api);
            fileObj = await api.sch_ManufactureData.getPngFile(prefix + "_sch.png");
          } else if (fmt === "sch_bom" && api.sch_ManufactureData) {
            await ensureActiveSchDocument(api);
            fileObj = await api.sch_ManufactureData.getBomFile(prefix + "_sch_bom.csv", "csv");
          } else if (fmt === "gerber" && api.pcb_ManufactureData) {
            await ensureActivePcbDocument(api, false);
            fileObj = await api.pcb_ManufactureData.getGerberFile(prefix + "_gerber.zip");
          } else if (fmt === "bom" && api.pcb_ManufactureData) {
            await ensureActivePcbDocument(api, false);
            fileObj = await api.pcb_ManufactureData.getBomFile(prefix + "_bom.csv", "csv");
          } else if ((fmt === "cpl" || fmt === "pick_and_place") && api.pcb_ManufactureData) {
            await ensureActivePcbDocument(api, false);
            fileObj = await api.pcb_ManufactureData.getPickAndPlaceFile(prefix + "_cpl.csv", "csv");
          } else if (fmt === "step" && api.pcb_ManufactureData) {
            await ensureActivePcbDocument(api, false);
            fileObj = await api.pcb_ManufactureData.get3DFile(prefix + ".step", "step");
          } else if (fmt === "pdf" && api.pcb_ManufactureData) {
            await ensureActivePcbDocument(api, false);
            fileObj = await api.pcb_ManufactureData.getPdfFile(prefix + "_pcb.pdf");
          } else if (fmt === "png" && api.pcb_ManufactureData) {
            await ensureActivePcbDocument(api, false);
            fileObj = await api.pcb_ManufactureData.getPngFile(prefix + "_pcb.png", 1600, 1200);
          } else if (fmt === "netlist" && api.pcb_ManufactureData) {
            await ensureActivePcbDocument(api, false);
            fileObj = await api.pcb_ManufactureData.getNetlistFile(prefix + "_netlist.net");
          }
        } catch (fmtErr) {
          errors.push({ format: fmt, error: fmtErr && fmtErr.message ? fmtErr.message : String(fmtErr) });
        }
        if (fileObj) {
          var serialized = await serializeAsync(fileObj);
          serialized.format = fmt;
          files.push(serialized);
        }
      }

      if (params.include_order_urls && api.pcb_ManufactureData) {
        try { orderUrls.pcb = await api.pcb_ManufactureData.getPcbOrderUrl(); } catch (_err) {}
        try { orderUrls.smt = await api.pcb_ManufactureData.getSmtComponentsOrderUrl(); } catch (_err) {}
      }

      return { fileCount: files.length, files: files, errors: errors, orderUrls: orderUrls };
    },

    raw_api: async function (params) {
      var api = getEda();
      var modName = params.module;
      var methodName = params.method;
      if (!modName || !methodName) throw new Error("module and method are required");
      var mod = api[modName];
      if (!mod) throw new Error("Unknown eda module: " + modName);
      var fn = mod[methodName];
      if (typeof fn !== "function") throw new Error("Unknown method: eda." + modName + "." + methodName);
      var args = Array.isArray(params.args) ? params.args : [];
      var result = await fn.apply(mod, args);
      return { result: await serializeAsync(result) };
    }
  };

  async function handleRpcRequest(msg) {
    var reqId = msg.id;
    var action = msg.action;
    var params = msg.params || {};
    var api = getEda();

    try {
      if (!api) {
        throw new Error("Global `eda` API object is not available");
      }
      var handler = ACTION_HANDLERS[action];
      if (!handler) {
        throw new Error("Unsupported action: " + action);
      }
      var data = await handler(params);
      sendWsJson({
        type: "rpc_response",
        id: reqId,
        ok: true,
        data: data
      });
    } catch (err) {
      sendWsJson({
        type: "rpc_response",
        id: reqId,
        ok: false,
        error: err && err.message ? err.message : String(err)
      });
    }
  }

  function onWsMessage(event) {
    var raw = event && event.data !== undefined ? event.data : event;
    var msg;
    try {
      msg = typeof raw === "string" ? JSON.parse(raw) : raw;
    } catch (_err) {
      return;
    }
    if (!msg || typeof msg !== "object") return;

    if (msg.type === "ping") {
      sendWsJson({ type: "pong", clientId: state.clientId, ts: Date.now() });
      return;
    }
    if (msg.type === "rpc_request") {
      handleRpcRequest(msg);
      return;
    }
    if (msg.type === "welcome") {
      state.connected = true;
      state.connecting = false;
      state.lastError = "";
    }
  }

  async function onWsConnected() {
    state.connected = true;
    state.connecting = false;
    state.lastError = "";
    if (state.connectTimer && typeof clearTimeout === "function") {
      clearTimeout(state.connectTimer);
      state.connectTimer = null;
    }
    var snapshot = await gatherEnvironmentSnapshot();
    sendWsJson({
      type: "hello",
      clientId: state.clientId,
      env: snapshot.env,
      project: snapshot.project,
      activeDoc: snapshot.activeDoc
    });
    showToast("AI 遥控桥接已连接 (" + state.wsUri + ")", "success", 3);
  }

  function connectBridge() {
    var api = getEda();
    if (!api || !api.sys_WebSocket) {
      return { ok: false, error: "eda.sys_WebSocket unavailable" };
    }
    state.manualDisconnect = false;
    state.wsUri = loadStoredWsUri();
    if (state.connected) {
      showToast("AI 遥控桥接已处于连接状态", "info", 2);
      return { ok: true, alreadyConnected: true, wsUri: state.wsUri };
    }
    state.connecting = true;
    if (state.connectTimer && typeof clearTimeout === "function") {
      clearTimeout(state.connectTimer);
      state.connectTimer = null;
    }
    if (typeof setTimeout === "function") {
      state.connectTimer = setTimeout(function () {
        if (!state.connected) {
          state.connecting = false;
        }
        state.connectTimer = null;
      }, 4000);
    }
    if (state.activeStarted && typeof setInterval === "function" && !state.reconnectTimer) {
      state.reconnectTimer = setInterval(function () {
        if (!state.manualDisconnect && !state.connected && !state.connecting) {
          connectBridge();
        }
      }, RECONNECT_INTERVAL_MS);
    }
    try {
      try { api.sys_WebSocket.close(WS_ID); } catch (_errClose) {}
      api.sys_WebSocket.register(WS_ID, state.wsUri, onWsMessage, onWsConnected);
      return { ok: true, wsUri: state.wsUri, clientId: state.clientId };
    } catch (err) {
      state.connected = false;
      state.connecting = false;
      if (state.connectTimer && typeof clearTimeout === "function") {
        clearTimeout(state.connectTimer);
        state.connectTimer = null;
      }
      state.lastError = err && err.message ? err.message : String(err);
      showToast("连接失败，请确认扩展已勾选「允许外部交互」: " + state.lastError, "error", 5);
      return { ok: false, error: state.lastError };
    }
  }

  function disconnectBridge() {
    var api = getEda();
    state.manualDisconnect = true;
    state.connected = false;
    state.connecting = false;
    if (state.connectTimer && typeof clearTimeout === "function") {
      clearTimeout(state.connectTimer);
      state.connectTimer = null;
    }
    if (state.reconnectTimer && typeof clearInterval === "function") {
      clearInterval(state.reconnectTimer);
      state.reconnectTimer = null;
    }
    if (api && api.sys_WebSocket) {
      try {
        api.sys_WebSocket.close(WS_ID);
      } catch (_err) {}
    }
    showToast("已断开 AI 遥控桥接", "info", 2);
    return { ok: true };
  }

  function showStatus() {
    var msg = state.connected
      ? "AI 遥控桥接运行中 | " + state.wsUri + " | ID: " + state.clientId
      : "AI 遥控桥接未连接 (" + state.wsUri + ")" + (state.lastError ? " | " + state.lastError : "");
    showToast(msg, state.connected ? "success" : "warn", 4);
    return {
      connected: state.connected,
      wsUri: state.wsUri,
      clientId: state.clientId,
      lastError: state.lastError
    };
  }

  function activate() {
    if (state.activeStarted) return;
    state.activeStarted = true;
    connectBridge();
    if (typeof setInterval === "function" && !state.reconnectTimer) {
      state.reconnectTimer = setInterval(function () {
        if (!state.manualDisconnect && !state.connected && !state.connecting) {
          connectBridge();
        }
      }, RECONNECT_INTERVAL_MS);
    }
  }

  if (typeof eda !== "undefined" && typeof window !== "undefined" && typeof setTimeout === "function") {
    setTimeout(activate, 800);
  }

  return {
    activate: activate,
    connectBridge: connectBridge,
    disconnectBridge: disconnectBridge,
    showStatus: showStatus,
    _actions: ACTION_HANDLERS,
    _serializeAsync: serializeAsync,
    _makeOrthogonalPath: makeOrthogonalPath
  };
})();

if (typeof module !== "undefined" && module.exports) {
  module.exports = edaEsbuildExportName;
}
