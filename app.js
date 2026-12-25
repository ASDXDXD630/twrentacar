document.addEventListener('DOMContentLoaded', () => {
  // ==========================================================================
  // 0. Performance Utilities
  // ==========================================================================
  // Debounce: 等待使用者停止輸入後才執行，避免頻繁 DOM 重建
  function debounce(fn, delay) {
    let timer;
    return function(...args) {
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), delay);
    };
  }
  // ==========================================================================
  // 1. Map Initialization (Default to Colorful Voyager Tiles)
  // ==========================================================================
  const map = L.map('map', {
    zoomControl: false,
    minZoom: 7,
    maxZoom: 18,
    preferCanvas: true       // 啟用 Canvas 渲染，大幅提升多邊形與線段的滑動流暢度
  }).setView([25.045, 121.545], 11); // Centered on Taipei comparison view

  L.control.zoom({ position: 'topleft' }).addTo(map);

  // OpenStreetMap Tile Layer (Free & Open Source, No API Key Required)
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    maxZoom: 19,
    keepBuffer: 4,          // 預載周圍 4 格 tile，滑動時不閃白
    updateWhenIdle: false,  // 持續滑動時也更新 tile（更順暢）
    updateWhenZooming: false // zoom 動畫期間不重載 tile
  }).addTo(map);

  // Marker Cluster Group
  // 修正：移除 disableClusteringAtZoom: 16 造成的 _maxZoom=15 假座標 Spiderfy 問題，
  // 改用隨縮放層級動態縮小的 maxClusterRadius，並自訂 clusterclick 確保點擊聚合點時優先放大至真實地理座標位置。
  const markerCluster = L.markerClusterGroup({
    maxClusterRadius: function(zoom) {
      if (zoom >= 16) return 2;   // zoom 16~18：僅座標完全重疊（<1公尺同場站）才聚合，其餘直接顯示真實位置
      if (zoom === 15) return 18; // zoom 15：約 40 公尺內才聚合
      if (zoom === 14) return 30;
      return 45;
    },
    showCoverageOnHover: false,
    spiderfyOnMaxZoom: false,
    zoomToBoundsOnClick: false,
    // chunkedLoading: 分批把 marker 加入地圖，避免一次塞幾百個 DOM 凍住 UI
    chunkedLoading: true,
    chunkInterval: 100,       // 每 100ms 處理一批
    chunkDelay: 50,           // 每批之間休息 50ms，讓主線程喘氣
    // animate 關掉可以減少 zoom 時的 layout thrashing，手機滑動更順暢
    animate: false,
    animateAddingMarkers: false, // 加 marker 不播動畫（省 GPU）
    iconCreateFunction: function(cluster) {
      const count = cluster.getChildCount();
      return L.divIcon({
        html: `<div class="custom-cluster"><span>${count}</span></div>`,
        className: 'custom-cluster-marker',
        iconSize: [36, 36],
        iconAnchor: [18, 18]
      });
    }
  }).addTo(map);

  // 點擊多站點聚合標誌（Cluster）時：
  // 優先縮放地圖至子站點自然拆開的真實地理座標位置，避免在中低縮放層級觸發 Spiderfy 產生左右對稱的假位置落差
  markerCluster.on('clusterclick', (e) => {
    const cluster = e.layer;
    let bottomCluster = cluster;
    while (bottomCluster._childClusters && bottomCluster._childClusters.length === 1) {
      bottomCluster = bottomCluster._childClusters[0];
    }

    const currentZoom = map.getZoom();
    const maxZoom = map.getMaxZoom();

    // 1. 若子站點在更高縮放層級可自然拆開為真實座標，直接縮放至該範圍顯示真實位置
    if (bottomCluster._zoom < markerCluster._maxZoom) {
      cluster.zoomToBounds({ padding: [45, 45] });
      return;
    }

    // 2. 若兩站點座標完全相同（連在最大縮放層級也重疊），但目前尚未放大至最大層級，先放大至最大層級再展開
    if (currentZoom < maxZoom) {
      map.setView(cluster.getLatLng(), maxZoom);
      setTimeout(() => {
        const children = cluster.getAllChildMarkers();
        if (children.length > 0) {
          const visibleParent = markerCluster.getVisibleParent(children[0]);
          if (visibleParent && typeof visibleParent.spiderfy === 'function') {
            visibleParent.spiderfy();
          }
        }
      }, 350);
      return;
    }

    // 3. 已在最大縮放層級且座標完全重疊時，才原地微幅展開供點擊
    cluster.spiderfy();
  });

  // Handle zoom-based cluster and line visibility
  // 用 requestAnimationFrame 包住，確保在瀏覽器畫完一幀後才改 DOM，避免 layout thrashing
  const mapEl = document.getElementById('map');
  let _zoomRafId = null;
  function handleZoomLevels() {
    if (_zoomRafId) cancelAnimationFrame(_zoomRafId);
    _zoomRafId = requestAnimationFrame(() => {
      const zoom = map.getZoom();

      // 0. 同步設定 #map 的縮放等級 CSS class，啟用 GPU 省電模式（縮小圓點與關閉動畫）
      if (mapEl) {
        mapEl.classList.toggle('zoom-low', zoom <= 9);
        mapEl.classList.toggle('zoom-medium', zoom >= 10 && zoom <= 12);
      }
      
      // 1. 管理 Marker Cluster
      if (zoom <= 9) {
        if (map.hasLayer(markerCluster)) map.removeLayer(markerCluster);
      } else {
        if (!map.hasLayer(markerCluster)) map.addLayer(markerCluster);
      }
      
      // 2. 管理 Nearby 鄰近連線
      if (zoom <= 9 || !toggleNearby.checked) {
        if (map.hasLayer(layers.nearby)) map.removeLayer(layers.nearby);
      } else {
        if (!map.hasLayer(layers.nearby)) map.addLayer(layers.nearby);
      }

      // 3. 管理全台軌道運輸路網與車站（高鐵 / 台鐵 / 捷運 / 輕軌分級與視窗裁切）
      updateTransitViewport();
    });
  }

  map.on('zoomend', handleZoomLevels);
  map.on('moveend', () => {
    requestAnimationFrame(updateTransitViewport);
  });

  // ==========================================================================
  // 2. Application State
  // ==========================================================================
  let urideStations = [];
  let gosmartStations = [];
  let irentStations = [];
  let metroLines = [];
  let metroStations = [];
  let allStations = []; // Combined array of roadside relocation stations
  let zoneData = { iRentOnly: [], GoSmartOnly: [], Overlap: [] };
  let nearbyLinesData = []; // Line geometries for stations within 200m (capped to 3 closest)
  
  // Map Layer Groups
  const layers = {
    zones: L.layerGroup().addTo(map),        // Outer dark mask + boundaries
    transitLines: L.layerGroup().addTo(map), // Taiwan THSR, TRA, MRT & LRT route lines
    metro: L.layerGroup().addTo(map),        // Taiwan THSR, TRA, MRT & LRT station markers
    nearby: L.layerGroup().addTo(map)        // Dash lines between close stations
  };

  let transitLineGroups = { thsr: [], tra: [], mrt: [] };
  let transitStationEntries = [];

  // Lookup table for markers interaction
  const markerLookup = {};
  let activeItemElement = null;
  let userLocationMarker = null;
  let searchTargetMarker = null;

  // ==========================================================================
  // 3. UI Element Selectors
  // ==========================================================================
  const searchInput = document.getElementById('search-input');
  const clearSearchBtn = document.getElementById('clear-search');
  const stationsListContainer = document.getElementById('stations-list');
  const resultsCount = document.getElementById('results-count');
  
  // Filter Checkboxes
  const toggleURide = document.getElementById('toggle-uride');
  const toggleGoSmart = document.getElementById('toggle-gosmart');
  const toggleiRent = document.getElementById('toggle-irent');
  const toggleNearby = document.getElementById('toggle-nearby');
  const toggleTransit = document.getElementById('toggle-transit');

  // Stats Elements
  const statTotal = document.getElementById('stat-total');
  const statURide = document.getElementById('stat-uride');
  const statGoSmart = document.getElementById('stat-gosmart');
  const statIRent = document.getElementById('stat-irent');
  const statZones = document.getElementById('stat-zones');

  // Quick Location Buttons
  const btnTaiwan = document.getElementById('zoom-taiwan');
  const btnNorth = document.getElementById('zoom-north');
  const btnCentral = document.getElementById('zoom-central');
  const btnSouth = document.getElementById('zoom-south');

  // Drawer Toggle UI Elements & Listeners
  const menuToggleBtn = document.getElementById('menu-toggle-btn');
  const closeSidebarBtn = document.getElementById('close-sidebar-btn');
  const sidebarPanel = document.getElementById('sidebar-panel');
  const sidebarOverlay = document.getElementById('sidebar-overlay');

  function openMobileSidebar() {
    if (!sidebarPanel || !sidebarOverlay) return;
    sidebarPanel.classList.add('active');
    sidebarOverlay.classList.add('active');
  }

  function closeMobileSidebar() {
    if (!sidebarPanel || !sidebarOverlay) return;
    sidebarPanel.classList.remove('active');
    sidebarOverlay.classList.remove('active');
  }

  if (menuToggleBtn && sidebarPanel && sidebarOverlay) {
    menuToggleBtn.addEventListener('click', openMobileSidebar);
    sidebarOverlay.addEventListener('click', closeMobileSidebar);
  }
  if (closeSidebarBtn) {
    closeSidebarBtn.addEventListener('click', closeMobileSidebar);
  }

  // 支援 Escape 鍵關閉側邊欄、搜尋下拉與彈窗
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeMobileSidebar();
      const modal = document.getElementById('app-launcher-modal');
      if (modal) modal.classList.remove('active');
      const resultsEl = document.getElementById('place-search-results');
      if (resultsEl) resultsEl.classList.remove('open');
    }
  });

  // 共用 L.divIcon 實例快取（避免每次篩選重建數千個物件）
  const SHARED_ICONS = {
    uride: L.divIcon({
      className: 'glow-marker brand-uride',
      html: '<div class="marker-dot"></div><div class="marker-pulse"></div>',
      iconSize: [14, 14],
      iconAnchor: [7, 7]
    }),
    gosmart: L.divIcon({
      className: 'glow-marker brand-gosmart',
      html: '<div class="marker-dot"></div><div class="marker-pulse"></div>',
      iconSize: [14, 14],
      iconAnchor: [7, 7]
    }),
    irent: L.divIcon({
      className: 'glow-marker brand-irent',
      html: '<div class="marker-dot"></div><div class="marker-pulse"></div>',
      iconSize: [14, 14],
      iconAnchor: [7, 7]
    }),
    nearby: L.divIcon({
      className: 'glow-marker brand-nearby',
      html: '<div class="marker-dot"></div><div class="marker-pulse"></div>',
      iconSize: [14, 14],
      iconAnchor: [7, 7]
    }),
    metro: L.divIcon({
      className: 'metro-station-marker',
      html: '<i class="fa-solid fa-train-subway metro-icon-mrt"></i>',
      iconSize: [16, 16],
      iconAnchor: [8, 8]
    })
  };

  // ==========================================================================
  // 4. Distance Math (Haversine Formula)
  // ==========================================================================
  function getDistance(lat1, lon1, lat2, lon2) {
    const R = 6371e3; // Earth's radius in meters
    const phi1 = lat1 * Math.PI / 180;
    const phi2 = lat2 * Math.PI / 180;
    const deltaPhi = (lat2 - lat1) * Math.PI / 180;
    const deltaLambda = (lon2 - lon1) * Math.PI / 180;

    const a = Math.sin(deltaPhi / 2) * Math.sin(deltaPhi / 2) +
              Math.cos(phi1) * Math.cos(phi2) *
              Math.sin(deltaLambda / 2) * Math.sin(deltaLambda / 2);
    const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));

    return R * c; // Distance in meters
  }

  // ==========================================================================
  // 5. Data Fetch & Process
  // ==========================================================================
  async function loadAllData() {
    try {
      // Fetch datasets in parallel
      const [urideRes, gosmartRes, irentRes, zonesRes, metroRes, metroStationsRes] = await Promise.all([
        fetch('data/uride_stations.json'),
        fetch('data/gosmart_stations.json'),
        fetch('data/irent_stations.json'), // iRent official web car stations
        fetch('data/zones.json'),
        fetch('data/metro_lines.json'),
        fetch('data/metro_stations.json')
      ]);

      urideStations = await urideRes.json();
      gosmartStations = await gosmartRes.json();
      irentStations = await irentRes.json();
      zoneData = await zonesRes.json();
      metroLines = await metroRes.json();
      metroStations = await metroStationsRes.json();

      // Combine all stations into a single array for calculation
      allStations = [
        ...urideStations.map(s => ({ ...s, brand: 'uride' })),
        ...gosmartStations.map(s => ({ ...s, brand: 'gosmart' })),
        ...irentStations.map(s => ({ ...s, brand: 'irent' }))
      ];

      // Reset nearby state
      allStations.forEach(s => {
        s.isNearby = false;
        s.nearbyStations = [];
      });

      // Calculate Cross-Brand Stations within 200m (capped to 3 closest)
      calculateNearbyHubs();

      // Draw everything
      initMapElements();
      updateStats();
      renderStationsList();
      handleZoomLevels(); // Evaluate first view zoom

    } catch (error) {
      console.error('資料載入或運算錯誤:', error);
      stationsListContainer.innerHTML = `
        <div class="list-placeholder">
          <i class="fa-solid fa-triangle-exclamation" style="color: var(--color-irent)"></i>
          <span>載入資料時發生錯誤，請重新整理網頁。</span>
        </div>
      `;
    }
  }

  function calculateNearbyHubs() {
    nearbyLinesData = [];
    const processedPairs = new Set();

    // 1. 空間網格索引 (Spatial Grid Index)：將 O(N^2) ~350萬次運算降至 O(N)
    // 0.0025 度約為 250~275 公尺，只需檢查自身與周圍 8 個網格即可涵蓋所有 <= 200m 的點
    const CELL_SIZE = 0.0025;
    const grid = new Map();

    allStations.forEach((s, idx) => {
      s._idx = idx;
      const gx = Math.floor(s.lat / CELL_SIZE);
      const gy = Math.floor(s.lng / CELL_SIZE);
      const key = `${gx}_${gy}`;
      if (!grid.has(key)) grid.set(key, []);
      grid.get(key).push(s);
    });

    allStations.forEach(s1 => {
      const gx = Math.floor(s1.lat / CELL_SIZE);
      const gy = Math.floor(s1.lng / CELL_SIZE);

      for (let dx = -1; dx <= 1; dx++) {
        for (let dy = -1; dy <= 1; dy++) {
          const cell = grid.get(`${gx + dx}_${gy + dy}`);
          if (!cell) continue;
          for (let k = 0; k < cell.length; k++) {
            const s2 = cell[k];
            if (s2._idx <= s1._idx || s1.brand === s2.brand) continue;
            const dist = getDistance(s1.lat, s1.lng, s2.lat, s2.lng);
            if (dist <= 200) {
              s1.nearbyStations.push({ station: s2, dist: dist });
              s2.nearbyStations.push({ station: s1, dist: dist });
            }
          }
        }
      }
    });

    // 2. Sort and cap nearby list to the 3 closest stations for EACH station
    allStations.forEach(s => {
      s.nearbyStations.sort((a, b) => a.dist - b.dist);
      // Keep only 3 closest
      s.nearbyStations = s.nearbyStations.slice(0, 3);
      s.isNearby = s.nearbyStations.length > 0;
    });

    // 3. Populate lines coordinates based on capped lists
    allStations.forEach(s1 => {
      s1.nearbyStations.forEach(ns => {
        const s2 = ns.station;
        // Build unique identifier key
        const pairKey = [s1.brand + '_' + s1.id, s2.brand + '_' + s2.id].sort().join('||');
        if (!processedPairs.has(pairKey)) {
          processedPairs.add(pairKey);
          nearbyLinesData.push({
            coords: [[s1.lat, s1.lng], [s2.lat, s2.lng]],
            s1: s1,
            s2: s2,
            dist: ns.dist
          });
        }
      });
    });
  }

  function getDefaultStationIcon(s) {
    return SHARED_ICONS[s.brand];
  }

  function isStationBrandChecked(s) {
    if (s.brand === 'uride') return toggleURide.checked;
    if (s.brand === 'gosmart') return toggleGoSmart.checked;
    if (s.brand === 'irent') return toggleiRent.checked;
    return false;
  }

  function shouldShowStation(s) {
    const anyBrandChecked = toggleURide.checked || toggleGoSmart.checked || toggleiRent.checked;
    // 若使用者將全部品牌都取消勾選、僅勾選「200m 他牌交會點」，則單獨顯示所有交會站點
    if (!anyBrandChecked && toggleNearby.checked) {
      return s.isNearby;
    }
    return isStationBrandChecked(s);
  }

  function updateStationVisibility() {
    const toAdd = [];
    const toRemove = [];
    allStations.forEach(s => {
      const m = markerLookup[`${s.brand}_${s.id}`];
      if (m) {
        const isCurrentlyOnMap = markerCluster.hasLayer(m);
        const shouldBeOnMap = shouldShowStation(s);
        if (shouldBeOnMap && !isCurrentlyOnMap) {
          toAdd.push(m);
        } else if (!shouldBeOnMap && isCurrentlyOnMap) {
          toRemove.push(m);
        }
      }
    });
    if (toRemove.length > 0) markerCluster.removeLayers(toRemove);
    if (toAdd.length > 0) markerCluster.addLayers(toAdd);
    updateMarkerIcons();
    drawNearbyLines();
    renderStationsList();
  }

  // ==========================================================================
  // 6. Draw Map Elements (Winding math for correct cutout hole rendering)
  // ==========================================================================
  function getPolygonWinding(coords) {
    let sum = 0;
    for (let i = 0; i < coords.length; i++) {
      const p1 = coords[i];
      const p2 = coords[(i + 1) % coords.length];
      sum += (p2[1] - p1[1]) * (p2[0] + p1[0]);
    }
    return sum >= 0 ? 'CW' : 'CCW';
  }

  function enforceWinding(coords, desiredWinding) {
    const cloned = coords.map(c => [...c]);
    const current = getPolygonWinding(cloned);
    if (current !== desiredWinding) {
      cloned.reverse();
    }
    return cloned;
  }

  function cleanStationShortName(name) {
    return name
      .replace(/^格上\s*GoSmart\s*/i, '')
      .replace(/^URiDE\s*/i, '')
      .replace(/^iRent\s*/i, '')
      .trim();
  }

  function extractLimitedHours(station) {
    const text = `${station.name || ''} ${station.address || ''}`;
    const m = text.match(/([0-2]?\d:[0-5]\d\s*[~～\-－]\s*[0-2]?\d:[0-5]\d)/);
    if (!m) return null;
    const norm = m[1].replace(/\s+/g, '').replace(/[～－-]/g, '~');
    if (norm === '00:00~23:59' || norm === '00:00~24:00' || norm === '0:00~23:59' || norm === '0:00~24:00') {
      return null;
    }
    return norm;
  }

  const TRANSIT_SVG = {
    // 高鐵：側面流線型子彈頭車鼻 SVG
    thsr: '<svg viewBox="0 0 20 14" width="14" height="10" fill="none" aria-hidden="true"><path d="M1 10.5h15.5c1.5 0 2.5-.8 2.5-1.8 0-1.2-1.8-2.8-4.5-4.2C12.2 3.3 9.5 2.5 6.5 2.5H1v8Z" fill="#fff"/><path d="M10.5 4.3h3.2c1.4.8 2.6 1.7 3.1 2.4h-6.3V4.3Z" fill="#ea580c"/><rect x="1" y="12" width="18" height="1.4" rx=".7" fill="#fed7aa"/></svg><span class="badge-tag">高鐵</span>',
    // 台鐵大站：正面雙黃頭燈傳統火車頭＋鐵軌枕木 SVG
    traMajor: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" aria-hidden="true"><rect x="5" y="2.8" width="14" height="14" rx="3" stroke="#fff" stroke-width="2" fill="rgba(255,255,255,0.16)"/><rect x="7.5" y="5.2" width="9" height="4.5" rx="1" fill="#fff"/><circle cx="8.6" cy="13.4" r="1.5" fill="#fde047"/><circle cx="15.4" cy="13.4" r="1.5" fill="#fde047"/><path d="M8 17l-2.6 4.2M16 17l2.6 4.2M6.2 19.6h11.6" stroke="#fff" stroke-width="1.9" stroke-linecap="round"/></svg>',
    // 台鐵一般區間站：精巧火車頭 SVG
    traMinor: '<svg viewBox="0 0 24 24" width="11" height="11" fill="none" aria-hidden="true"><rect x="5" y="3" width="14" height="14" rx="3" stroke="#fff" stroke-width="2.2"/><rect x="7.5" y="5.5" width="9" height="4.5" rx="1" fill="#fff"/><circle cx="8.8" cy="13.5" r="1.4" fill="#fff"/><circle cx="15.2" cy="13.5" r="1.4" fill="#fff"/><path d="M8 17l-2.2 3.8M16 17l2.2 3.8" stroke="#fff" stroke-width="2" stroke-linecap="round"/></svg>',
    // 捷運：專屬幾何粗體 [M] Metro 標誌（與火車頭完全區隔）
    mrt: '<svg viewBox="0 0 20 20" width="12" height="12" fill="none" aria-hidden="true"><path d="M3.2 15.6V4.4h2.7L10 11l4.1-6.6h2.7v11.2h-2.5V8.7l-3.3 5.3H9L5.7 8.7v6.9H3.2Z" fill="#fff"/></svg>',
    // 輕軌：帶集電弓電車 SVG
    lrt: '<svg viewBox="0 0 20 20" width="11" height="11" fill="none" aria-hidden="true"><path d="M7 2.5h6M10 2.5v2.3" stroke="#fff" stroke-width="1.7" stroke-linecap="round"/><rect x="4.5" y="4.8" width="11" height="11" rx="2.5" stroke="#fff" stroke-width="1.8"/><rect x="6.5" y="6.8" width="7" height="3.6" rx=".8" fill="#fff"/><circle cx="7.5" cy="13.2" r="1.1" fill="#fff"/><circle cx="12.5" cy="13.2" r="1.1" fill="#fff"/></svg>'
  };

  function buildTransitPopupHtml(st) {
    const badgeMap = {
      thsr: { cls: 'transit-thsr-badge', text: '台灣高鐵車站' },
      tra: { cls: 'transit-tra-badge', text: st.major ? '台鐵主要大站（自強／普悠瑪停靠）' : '台鐵區間車站' },
      mrt: { cls: 'transit-mrt-badge', text: st.system || '捷運車站' },
      lrt: { cls: 'transit-lrt-badge', text: st.system || '輕軌車站' }
    };
    const b = badgeMap[st.category] || badgeMap.mrt;

    // 動態搜尋 500m 內最近的共享租車據點（前 3 筆）
    const nearbyCars = [];
    for (let i = 0; i < allStations.length; i++) {
      const s = allStations[i];
      if (Math.abs(s.lat - st.lat) > 0.0055 || Math.abs(s.lng - st.lng) > 0.0055) continue;
      const d = getDistance(st.lat, st.lng, s.lat, s.lng);
      if (d <= 500) nearbyCars.push({ station: s, dist: d });
    }
    nearbyCars.sort((a, b) => a.dist - b.dist);
    const topCars = nearbyCars.slice(0, 3);

    let carsHtml = '<p style="font-size: 10px; color: var(--text-muted); margin-top: 8px;">500 公尺內暫無觀測租車據點</p>';
    if (topCars.length > 0) {
      carsHtml = `
        <div style="margin-top: 8px; border-top: 1px solid var(--border-light); padding-top: 6px;">
          <strong style="color: #38bdf8; font-size: 10.5px;"><i class="fa-solid fa-car-side"></i> 出站 500m 內租車據點（共 ${nearbyCars.length} 站）：</strong>
          <ul style="list-style: none; margin-top: 4px; padding-left: 2px;">
            ${topCars.map(item => {
              const brandName = item.station.brand === 'uride' ? 'URiDE' : (item.station.brand === 'gosmart' ? 'GoSmart' : 'iRent');
              return `<li style="font-size: 10px; color: var(--text-secondary); margin-bottom: 2px;">• <strong>${brandName}</strong> [${cleanStationShortName(item.station.name)}] &rarr; <strong>${Math.round(item.dist)}m</strong></li>`;
            }).join('')}
          </ul>
        </div>
      `;
    }

    const gmapsUrl = `https://www.google.com/maps/dir/?api=1&destination=${st.lat},${st.lng}`;
    return `
      <div class="custom-popup-content">
        <span class="popup-brand-badge ${b.cls}">${b.text}</span>
        <h4>${st.name}</h4>
        <p><i class="fa-solid fa-compass"></i>${st.lat.toFixed(5)}, ${st.lng.toFixed(5)}</p>
        ${carsHtml}
        <div class="popup-action-btn-container" style="margin-top: 10px; border-top: 1px solid var(--border-light); padding-top: 8px;">
          <a class="nav-btn" href="${gmapsUrl}" target="_blank" rel="noopener noreferrer">
            <i class="fa-solid fa-diamond-turn-right"></i> Google Maps 導航至車站
          </a>
        </div>
      </div>
    `;
  }

  function updateTransitViewport() {
    const zoom = Math.round(map.getZoom());
    if (mapEl) {
      mapEl.dataset.zoom = String(zoom);
    }

    const enabled = !toggleTransit || toggleTransit.checked;
    if (!enabled) {
      layers.transitLines.clearLayers();
      layers.metro.clearLayers();
      return;
    }

    // 1. 依縮放層級控制高鐵 / 台鐵 / 捷運輕軌路線顯隱
    const syncLineGroup = (arr, shouldShow) => {
      for (let i = 0; i < arr.length; i++) {
        const poly = arr[i];
        const has = layers.transitLines.hasLayer(poly);
        if (shouldShow && !has) layers.transitLines.addLayer(poly);
        else if (!shouldShow && has) layers.transitLines.removeLayer(poly);
      }
    };
    syncLineGroup(transitLineGroups.thsr, zoom >= 8);
    syncLineGroup(transitLineGroups.tra, zoom >= 9);
    syncLineGroup(transitLineGroups.mrt, zoom >= 10);

    // 2. 依縮放層級與目前螢幕視窗範圍（Viewport Culling）動態掛載車站標記，維持 60fps
    if (zoom < 8) {
      layers.metro.clearLayers();
      return;
    }

    const bounds = map.getBounds().pad(0.25);
    for (let i = 0; i < transitStationEntries.length; i++) {
      const entry = transitStationEntries[i];
      const st = entry.st;
      let tierPass = false;
      if (st.category === 'thsr') {
        tierPass = zoom >= 8;
      } else if (st.category === 'tra') {
        tierPass = st.major ? zoom >= 10 : zoom >= 12;
      } else {
        tierPass = st.major ? zoom >= 11 : zoom >= 12;
      }

      const shouldShow = tierPass && bounds.contains([st.lat, st.lng]);
      const has = layers.metro.hasLayer(entry.marker);
      if (shouldShow && !has) {
        layers.metro.addLayer(entry.marker);
      } else if (!shouldShow && has) {
        layers.metro.removeLayer(entry.marker);
      }
    }
  }

  function normalizeZoneRings(coords) {
    if (!Array.isArray(coords) || coords.length === 0) return [];
    // 相容舊版單環 [[lat, lng], ...] 與新版 GIS 多環含山林內洞 [[[lat, lng], ...], [hole1], ...]
    const rawRings = (typeof coords[0][0] === 'number') ? [coords] : coords;
    return rawRings
      .filter(r => Array.isArray(r) && r.length >= 3)
      .map((ring, idx) => enforceWinding(ring, idx === 0 ? 'CW' : 'CCW'));
  }

  function renderZonesLayer() {
    layers.zones.clearLayers();
    const showIRent = !toggleiRent || toggleiRent.checked;
    const showGoSmart = !toggleGoSmart || toggleGoSmart.checked;

    // 若使用者同時取消勾選 iRent 與 GoSmart（例如僅檢視 URiDE 或純鐵道地圖），則關閉路邊隨還遮罩
    if (!showIRent && !showGoSmart) {
      return;
    }

    const outerBoundary = enforceWinding([
      [28.0, 118.0],
      [28.0, 123.5],
      [21.0, 123.5],
      [21.0, 118.0]
    ], 'CW');

    let activeMaskRings = [];
    const polygonsToDraw = [];

    if (showIRent && showGoSmart) {
      if (Array.isArray(zoneData.maskRings) && zoneData.maskRings.length > 0) {
        activeMaskRings = zoneData.maskRings;
      } else {
        [...(zoneData.Overlap || []), ...(zoneData.iRentOnly || []), ...(zoneData.GoSmartOnly || [])].forEach(z => {
          activeMaskRings.push(...normalizeZoneRings(z.coords));
        });
      }
      (zoneData.iRentOnly || []).forEach(z => polygonsToDraw.push({
        rings: normalizeZoneRings(z.coords),
        color: z.color || '#e30022',
        fillOpacity: 0.14,
        weight: 1.5,
        opacity: 0.72
      }));
      (zoneData.GoSmartOnly || []).forEach(z => polygonsToDraw.push({
        rings: normalizeZoneRings(z.coords),
        color: z.color || '#0070bc',
        fillOpacity: 0.16,
        weight: 1.5,
        opacity: 0.72
      }));
      (zoneData.Overlap || []).forEach(z => polygonsToDraw.push({
        rings: normalizeZoneRings(z.coords),
        color: z.color || '#f97316',
        fillOpacity: 0.19,
        weight: 1.8,
        opacity: 0.82
      }));
    } else if (showIRent) {
      // 單獨檢視 iRent 完整路邊隨還範圍（北北基桃竹、台中、台南、高雄）
      const hasGoSmartOnly = Array.isArray(zoneData.GoSmartOnly) && zoneData.GoSmartOnly.length > 0;
      if (!hasGoSmartOnly && Array.isArray(zoneData.maskRings) && zoneData.maskRings.length > 0) {
        activeMaskRings = zoneData.maskRings;
      } else {
        [...(zoneData.Overlap || []), ...(zoneData.iRentOnly || [])].forEach(z => {
          activeMaskRings.push(...normalizeZoneRings(z.coords));
        });
      }
      [...(zoneData.Overlap || []), ...(zoneData.iRentOnly || [])].forEach(z => polygonsToDraw.push({
        rings: normalizeZoneRings(z.coords),
        color: '#e30022',
        fillOpacity: 0.15,
        weight: 1.5,
        opacity: 0.75
      }));
    } else if (showGoSmart) {
      // 單獨檢視格上 GoSmart 路邊隨還範圍（雙北桃核心都會街廓）
      [...(zoneData.Overlap || []), ...(zoneData.GoSmartOnly || [])].forEach(z => {
        const rings = normalizeZoneRings(z.coords);
        activeMaskRings.push(...rings);
        polygonsToDraw.push({
          rings,
          color: '#0070bc',
          fillOpacity: 0.18,
          weight: 1.7,
          opacity: 0.82
        });
      });
    }

    if (activeMaskRings.length > 0) {
      const darkMask = L.polygon([outerBoundary, ...activeMaskRings], {
        color: 'none',
        stroke: false,
        fillColor: '#0f131c',
        fillOpacity: 0.66,
        fillRule: 'evenodd',
        interactive: false
      }).addTo(layers.zones);
      if (typeof darkMask.bringToBack === 'function') darkMask.bringToBack();
    }

    const drawnPolys = [];
    polygonsToDraw.forEach(item => {
      if (!item.rings || item.rings.length === 0) return;
      const poly = L.polygon(item.rings, {
        color: item.color,
        fillColor: item.color,
        fillOpacity: item.fillOpacity,
        weight: item.weight,
        opacity: item.opacity,
        dashArray: '4, 3',
        fillRule: 'evenodd',
        interactive: false
      }).addTo(layers.zones);
      drawnPolys.push(poly);
    });

    // 確保 Canvas 模式下動態切換品牌時，區域色塊與遮罩永遠維持在鐵道路線與鄰近連線下方
    for (let i = drawnPolys.length - 1; i >= 0; i--) {
      if (typeof drawnPolys[i].bringToBack === 'function') drawnPolys[i].bringToBack();
    }
    layers.zones.eachLayer(layer => {
      if (layer.options && layer.options.stroke === false && typeof layer.bringToBack === 'function') {
        layer.bringToBack();
      }
    });
  }

  function initMapElements() {
    // Clear existing layer groups & clusters
    layers.zones.clearLayers();
    layers.transitLines.clearLayers();
    layers.metro.clearLayers();
    layers.nearby.clearLayers();
    markerCluster.clearLayers();
    transitLineGroups = { thsr: [], tra: [], mrt: [] };
    transitStationEntries = [];

    // A. Render GIS Roadside Operating Zones & Outer Dark Mask
    renderZonesLayer();

    // B. Build Taiwan Rail & Transit Route Lines (THSR / TRA / MRT / LRT)
    metroLines.forEach(line => {
      const cat = line.category || 'mrt';
      let weight = 3.5;
      let opacity = 0.82;
      let dashArray = null;
      if (cat === 'thsr') {
        weight = 3.2;
        opacity = 0.9;
      } else if (cat === 'tra') {
        weight = 2.0;
        opacity = 0.68;
        dashArray = '6, 4';
      }
      const poly = L.polyline(line.coords, {
        color: line.color,
        weight: weight,
        opacity: opacity,
        dashArray: dashArray,
        className: `metro-route-line transit-line-${cat}`,
        interactive: false
      });
      if (cat === 'thsr') transitLineGroups.thsr.push(poly);
      else if (cat === 'tra') transitLineGroups.tra.push(poly);
      else transitLineGroups.mrt.push(poly);
    });

    // C. Build Taiwan Rail & Transit Station Markers (Distinct THSR / TRA Major / MRT / LRT Icons)
    metroStations.forEach(st => {
      const cat = st.category || 'mrt';
      const isThsr = cat === 'thsr';
      const isMajor = Boolean(st.major);

      let iconW = 19;
      let iconH = 19;
      let badgeInnerHtml = TRANSIT_SVG.mrt;
      let labelHtml = st.label || st.name;

      if (isThsr) {
        iconW = 48;
        iconH = 22;
        badgeInnerHtml = TRANSIT_SVG.thsr;
      } else if (cat === 'tra') {
        if (isMajor) {
          iconW = 26;
          iconH = 26;
          badgeInnerHtml = TRANSIT_SVG.traMajor;
          labelHtml = `<span class="tra-express-tag">台鐵</span>${labelHtml}`;
        } else {
          iconW = 18;
          iconH = 18;
          badgeInnerHtml = TRANSIT_SVG.traMinor;
        }
      } else if (cat === 'mrt') {
        iconW = isMajor ? 21 : 19;
        iconH = iconW;
        badgeInnerHtml = TRANSIT_SVG.mrt;
      } else if (cat === 'lrt') {
        iconW = 17;
        iconH = 17;
        badgeInnerHtml = TRANSIT_SVG.lrt;
      }

      const divIcon = L.divIcon({
        className: 'transit-marker-wrap',
        html: `<div class="transit-pin transit-${cat}${isMajor ? ' is-major' : ''}">` +
              `<span class="transit-badge" style="--transit-color:${st.color || '#0284c7'}">${badgeInnerHtml}</span>` +
              `<span class="transit-label">${labelHtml}</span>` +
              `</div>`,
        iconSize: [iconW, iconH],
        iconAnchor: [iconW / 2, iconH / 2]
      });

      const zOffset = isThsr ? -60 : (cat === 'tra' && isMajor ? -80 : (cat === 'tra' ? -130 : -160));
      const marker = L.marker([st.lat, st.lng], {
        icon: divIcon,
        zIndexOffset: zOffset
      }).bindPopup(() => buildTransitPopupHtml(st));

      transitStationEntries.push({ st, marker });
    });
    updateTransitViewport();

    // D. Draw Dash Polylines for Nearby Stations
    drawNearbyLines();

    // E. Add Physical Station Markers to the Cluster Group
    const initialMarkers = [];
    allStations.forEach(s => {
      const icon = (s.isNearby && toggleNearby.checked) ? SHARED_ICONS.nearby : getDefaultStationIcon(s);

      let brandLabel = '';
      if (s.brand === 'uride') brandLabel = '<span class="popup-brand-badge uride">URiDE 恣意租還</span>';
      if (s.brand === 'gosmart') brandLabel = '<span class="popup-brand-badge gosmart">GoSmart 共享車</span>';
      if (s.brand === 'irent') brandLabel = '<span class="popup-brand-badge irent">iRent 官網據點</span>';

      let nearbyInfoHtml = '';
      if (s.isNearby) {
        nearbyInfoHtml = `
          <div class="popup-nearby-alert" style="margin-top: 10px; border-top: 1px solid var(--border-light); padding-top: 8px;">
            <strong style="color: var(--color-nearby); font-size: 11px;"><i class="fa-solid fa-circle-nodes"></i> 最近交會點（200m）：</strong>
            <ul style="list-style: none; margin-top: 4px; padding-left: 2px;">
              ${s.nearbyStations.map(ns => {
                const other = ns.station;
                const brandName = other.brand === 'uride' ? 'URiDE' : (other.brand === 'gosmart' ? 'GoSmart' : 'iRent');
                return `<li style="font-size: 10px; color: var(--text-secondary); margin-bottom: 2px;">
                  • <strong>${brandName}</strong> [${cleanStationShortName(other.name)}] &rarr; <strong>${Math.round(ns.dist)}公尺</strong>
                </li>`;
              }).join('')}
            </ul>
          </div>
        `;
      }

      const limitedHours = extractLimitedHours(s);
      const hoursAlertHtml = limitedHours
        ? `<div class="popup-hours-alert"><strong><i class="fa-regular fa-clock"></i> 限時開放：${limitedHours}</strong><span>非 24 小時場站；跨越打烊時段於官方 App 中會自動隱藏無法借還</span></div>`
        : '';

      const sourceNoteHtml = s.brand === 'irent'
        ? '<p class="popup-source-note"><i class="fa-solid fa-circle-info"></i> 官網據點資料，實際可借車輛請以 App 為準</p>'
        : '';

      const gmapsUrl = `https://www.google.com/maps/dir/?api=1&destination=${s.lat},${s.lng}`;

      const popupContent = `
        <div class="custom-popup-content">
          ${brandLabel}
          ${s.isNearby ? '<span class="popup-brand-badge nearby" style="margin-left: 6px;"><i class="fa-solid fa-arrows-left-right"></i> 交會點</span>' : ''}
          <h4>${s.name}</h4>
          <p><i class="fa-solid fa-location-dot"></i>${s.address || '無詳細地址資料'}</p>
          <p><i class="fa-solid fa-compass"></i>${s.lat.toFixed(5)}, ${s.lng.toFixed(5)}</p>
          ${hoursAlertHtml}
          ${sourceNoteHtml}
          ${nearbyInfoHtml}
          <div class="popup-action-btn-container" style="margin-top: 12px; border-top: 1px solid var(--border-light); padding-top: 10px; display: flex; gap: 8px;">
            <button class="rent-btn rent-${s.brand}" style="flex: 1;" onclick="triggerRentApp('${s.brand}')">
              <i class="fa-solid fa-car-side"></i> 租車去
            </button>
            <a class="nav-btn" href="${gmapsUrl}" target="_blank" rel="noopener noreferrer" title="開啟 Google Maps 導航">
              <i class="fa-solid fa-diamond-turn-right"></i> 導航
            </a>
          </div>
        </div>
      `;

      const marker = L.marker([s.lat, s.lng], { icon: icon }).bindPopup(popupContent);

      if (shouldShowStation(s)) {
        initialMarkers.push(marker);
      }

      markerLookup[`${s.brand}_${s.id}`] = marker;
    });

    if (initialMarkers.length > 0) {
      markerCluster.addLayers(initialMarkers);
    }
  }

  function drawNearbyLines() {
    layers.nearby.clearLayers();
    if (!toggleNearby.checked) return;

    nearbyLinesData.forEach(line => {
      const showS1 = shouldShowStation(line.s1);
      const showS2 = shouldShowStation(line.s2);

      if (showS1 && showS2) {
        // 注意：preferCanvas 模式下 HTML5 Canvas 不支援 CSS 變數 var(...)，必須使用實際色碼 #e830f8
        L.polyline(line.coords, {
          color: '#e830f8',
          weight: 1.8,
          opacity: 0.75,
          dashArray: '4, 4',
          className: 'nearby-link-line'
        }).bindPopup(`
          <div class="custom-popup-content">
            <span class="popup-brand-badge nearby"><i class="fa-solid fa-arrows-left-right"></i> 鄰近交會連線</span>
            <p><strong>${line.s1.name}</strong> (${line.s1.brand.toUpperCase()})</p>
            <p style="text-align: center; margin: 4px 0; color: var(--color-nearby); font-weight: 800;">
              &larr; 相距約 ${Math.round(line.dist)} 公尺 &rarr;
            </p>
            <p><strong>${line.s2.name}</strong> (${line.s2.brand.toUpperCase()})</p>
          </div>
        `).addTo(layers.nearby);
      }
    });
  }

  function updateMarkerIcons() {
    const showNearbyGlow = toggleNearby.checked;
    allStations.forEach(s => {
      if (!s.isNearby) return; // 只有交會站點的圖示會隨 toggleNearby 改變，大幅節省 DOM 操作
      const marker = markerLookup[`${s.brand}_${s.id}`];
      if (marker) {
        const targetIcon = showNearbyGlow ? SHARED_ICONS.nearby : getDefaultStationIcon(s);
        marker.setIcon(targetIcon);
      }
    });
  }

  // ==========================================================================
  // 7. Update Stats Counters
  // ==========================================================================
  function updateStats() {
    const urideCount = urideStations.length;
    const gosmartCount = gosmartStations.length;
    const irentCount = irentStations.length;

    if (statURide) statURide.textContent = urideCount;
    if (statGoSmart) statGoSmart.textContent = gosmartCount;
    if (statIRent) statIRent.textContent = irentCount;
    if (statTotal) statTotal.textContent = urideCount + gosmartCount + irentCount;
    
    // Display total zones count in stats (Overlap + iRentOnly + GoSmartOnly)
    const zonesCount = (zoneData.iRentOnly?.length || 0) + (zoneData.GoSmartOnly?.length || 0) + (zoneData.Overlap?.length || 0);
    if (statZones) {
      statZones.textContent = zonesCount;
      const zonesLabel = statZones.previousElementSibling;
      if (zonesLabel) {
        zonesLabel.innerHTML = `<i class="fa-solid fa-draw-polygon" style="color: #ffffff"></i> 隨還營運邊界區域數`;
      }
    }
  }

  // ==========================================================================
  // 8. Sidebar List Render (批次虛擬滾動渲染 + 多關鍵字搜尋)
  // ==========================================================================
  const LIST_BATCH_SIZE = 80;
  let currentFilteredStations = [];
  let currentRenderedCount = 0;

  function appendNextStationBatch() {
    if (currentRenderedCount >= currentFilteredStations.length) return;
    const fragment = document.createDocumentFragment();
    const limit = Math.min(currentRenderedCount + LIST_BATCH_SIZE, currentFilteredStations.length);
    for (let i = currentRenderedCount; i < limit; i++) {
      fragment.appendChild(createStationListItem(currentFilteredStations[i]));
    }
    stationsListContainer.appendChild(fragment);
    currentRenderedCount = limit;
  }

  stationsListContainer.addEventListener('scroll', () => {
    if (stationsListContainer.scrollTop + stationsListContainer.clientHeight >= stationsListContainer.scrollHeight - 240) {
      appendNextStationBatch();
    }
  }, { passive: true });

  function renderStationsList() {
    const rawSearch = searchInput.value.trim().toLowerCase();
    const keywords = rawSearch ? rawSearch.split(/\s+/) : [];
    stationsListContainer.innerHTML = '';
    stationsListContainer.scrollTop = 0;

    const filtered = [];
    for (let i = 0; i < allStations.length; i++) {
      const s = allStations[i];
      if (!shouldShowStation(s)) continue;

      if (keywords.length > 0) {
        const haystack = `${s.name} ${s.address} ${s.brand}`.toLowerCase();
        let allMatched = true;
        for (let k = 0; k < keywords.length; k++) {
          if (!haystack.includes(keywords[k])) {
            allMatched = false;
            break;
          }
        }
        if (!allMatched) continue;
      }
      filtered.push(s);
    }

    filtered.sort((a, b) => {
      if (a.isNearby && !b.isNearby) return -1;
      if (!a.isNearby && b.isNearby) return 1;
      return a.name.localeCompare(b.name, 'zh-Hant-TW');
    });

    currentFilteredStations = filtered;
    currentRenderedCount = 0;
    resultsCount.textContent = filtered.length;

    if (filtered.length === 0) {
      stationsListContainer.innerHTML = `
        <div class="list-placeholder">
          <i class="fa-solid fa-magnifying-glass-minus"></i>
          <span>無符合篩選條件的據點</span>
        </div>
      `;
      return;
    }

    appendNextStationBatch();
  }

  function createStationListItem(station) {
    const card = document.createElement('div');
    card.className = `station-item brand-${station.brand}`;
    if (station.isNearby && toggleNearby.checked) {
      card.style.borderColor = 'rgba(217, 70, 239, 0.4)';
    }

    let badgesHtml = '';
    if (station.brand === 'uride') {
      badgesHtml = '<span class="brand-badge uride">URiDE</span>';
    } else if (station.brand === 'gosmart') {
      badgesHtml = '<span class="brand-badge gosmart">GoSmart</span>';
    } else if (station.brand === 'irent') {
      badgesHtml = '<span class="brand-badge irent">iRent</span>';
    }
    const limitedHours = extractLimitedHours(station);
    if (limitedHours) {
      badgesHtml += ` <span class="brand-badge hours-warn" title="非24小時開放，打烊時段官方App會自動隱藏"><i class="fa-regular fa-clock"></i> ${limitedHours}</span>`;
    }
    if (station.isNearby) {
      badgesHtml += ` <span class="brand-badge nearby" title="200公尺內有他牌據點"><i class="fa-solid fa-arrows-left-right"></i> 交會</span>`;
    }

    card.innerHTML = `
      <div class="station-item-header">
        <span class="station-item-name">${station.name}</span>
        <div class="badges-wrapper" style="display: flex; gap: 4px;">
          ${badgesHtml}
        </div>
      </div>
      <div class="station-item-address">
        <i class="fa-solid fa-location-dot"></i>
        <span>${station.address || '無詳細地址資料'}</span>
      </div>
    `;

    card.addEventListener('click', () => {
      if (activeItemElement) {
        activeItemElement.classList.remove('active');
        activeItemElement.style.boxShadow = 'none';
      }
      card.classList.add('active');
      activeItemElement = card;

      // Expand cluster to target marker first
      const marker = markerLookup[`${station.brand}_${station.id}`];
      if (marker) {
        markerCluster.zoomToShowLayer(marker, () => {
          marker.openPopup();
        });
      }

      // Close sidebar drawer to show the map
      closeMobileSidebar();
    });

    return card;
  }

  // ==========================================================================
  // 9. Event Listeners (Brand Toggle handles Marker addition/removal from Cluster)
  // ==========================================================================
  toggleURide.addEventListener('change', updateStationVisibility);
  toggleGoSmart.addEventListener('change', () => {
    renderZonesLayer();
    updateStationVisibility();
  });
  toggleiRent.addEventListener('change', () => {
    renderZonesLayer();
    updateStationVisibility();
  });
  toggleNearby.addEventListener('change', updateStationVisibility);
  if (toggleTransit) toggleTransit.addEventListener('change', updateTransitViewport);

  // Search input events — debounce 200ms 防止每個按鍵都重建 DOM 列表
  const debouncedRenderList = debounce(renderStationsList, 200);
  searchInput.addEventListener('input', () => {
    clearSearchBtn.style.display = searchInput.value.length > 0 ? 'block' : 'none';
    debouncedRenderList();
  });

  clearSearchBtn.addEventListener('click', () => {
    searchInput.value = '';
    clearSearchBtn.style.display = 'none';
    renderStationsList();
    searchInput.focus();
  });

  // Location shortcuts zooming
  btnTaiwan.addEventListener('click', () => {
    map.flyTo([23.85, 120.95], 8, { duration: 1.2 });
  });

  btnNorth.addEventListener('click', () => {
    map.flyTo([25.04, 121.52], 12, { duration: 1.2 });
  });

  btnCentral.addEventListener('click', () => {
    map.flyTo([24.15, 120.65], 12, { duration: 1.2 });
  });

  btnSouth.addEventListener('click', () => {
    map.flyTo([22.78, 120.29], 11, { duration: 1.2 });
  });

  // Find Nearest Car Logic
  const btnFindNearest = document.getElementById('btn-find-nearest');
  btnFindNearest.addEventListener('click', () => {
    if (!navigator.geolocation) {
      alert('您的瀏覽器不支援定位功能。');
      return;
    }

    const originalText = btnFindNearest.innerHTML;
    btnFindNearest.disabled = true;
    btnFindNearest.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> 定位中...';

    navigator.geolocation.getCurrentPosition(
      (position) => {
        const uLat = position.coords.latitude;
        const uLng = position.coords.longitude;

        // Draw user custom pulsating GPS marker
        const userIcon = L.divIcon({
          className: 'user-gps-marker',
          html: '<div class="user-gps-dot"></div><div class="user-gps-pulse"></div>',
          iconSize: [20, 20],
          iconAnchor: [10, 10]
        });

        if (userLocationMarker) {
          map.removeLayer(userLocationMarker);
        }
        userLocationMarker = L.marker([uLat, uLng], { icon: userIcon }).addTo(map).bindPopup('您的目前位置');

        // Find nearest station from pool
        let nearestStation = null;
        let minDistance = Infinity;

        // Search active stations first, fallback to all stations
        const activeStations = allStations.filter(s => shouldShowStation(s));
        const searchPool = activeStations.length > 0 ? activeStations : allStations;

        searchPool.forEach(s => {
          const dist = getDistance(uLat, uLng, s.lat, s.lng);
          if (dist < minDistance) {
            minDistance = dist;
            nearestStation = s;
          }
        });

        btnFindNearest.disabled = false;
        btnFindNearest.innerHTML = originalText;

        if (nearestStation) {
          // Pan to nearest station
          map.flyTo([nearestStation.lat, nearestStation.lng], 15, { duration: 1.5 });
          
          setTimeout(() => {
            const marker = markerLookup[`${nearestStation.brand}_${nearestStation.id}`];
            if (marker) {
              markerCluster.zoomToShowLayer(marker, () => {
                marker.openPopup();
              });
            }
          }, 1600);
        } else {
          alert('目前地圖上沒有任何據點可供搜尋。');
        }
      },
      (error) => {
        console.error('定位失敗:', error);
        alert('無法取得您的位置，請確認您的手機或瀏覽器已啟用 GPS 定位服務，並授權此網頁存取位置權限。');
        btnFindNearest.disabled = false;
        btnFindNearest.innerHTML = originalText;
      },
      {
        enableHighAccuracy: true,
        timeout: 8000,
        maximumAge: 0
      }
    );
  });

  // Global App Launcher Redirection Logic
  // ── App 設定資料表 ──────────────────────────────────────────────────────────
  // Android package ID 請以 Google Play 網址確認：
  //   play.google.com/store/apps/details?id=<package_id>
  // iOS App Store ID 請以官方頁面確認
  const APP_CONFIG = {
    irent: {
      name: '和雲 iRent',
      webUrl: 'https://www.easyrent.com.tw/irent/web/',
      androidPackage: 'com.cht.easyrent.irent',         // 已修正（舊：com.easyrent.easyrent）
      iosAppId: '929007421',
      iosStoreUrl: 'https://apps.apple.com/tw/app/irent/id929007421',
      scheme: 'easyrent://'
    },
    gosmart: {
      name: '格上 GoSmart',
      webUrl: 'https://www.car-plus.com.tw/',
      androidPackage: 'com.carplus.gosmart',             // 已修正（舊：tw.com.carplus.gosmart）
      iosAppId: '1527633276',                            // 已修正（舊：1500552794）
      iosStoreUrl: 'https://apps.apple.com/tw/app/%E6%A0%BC%E4%B8%8AgoSmart/id1527633276',
      scheme: 'gosmart://'
    },
    uride: {
      name: '中租 URiDE',
      webUrl: 'https://www.uridego.com.tw/',
      androidPackage: 'tw.com.chailease.android.shareCar', // 已修正（舊：tw.com.chailease.uride）
      iosAppId: '6471373507',
      iosStoreUrl: 'https://apps.apple.com/tw/app/uride/id6471373507',
      scheme: 'uride://'
    }
  };

  window.triggerRentApp = function(brand) {
    const cfg = APP_CONFIG[brand];
    if (!cfg) return;

    const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream;
    const isAndroid = /Android/.test(navigator.userAgent);

    // ── Modal 文字設定 ──────────────────────────────────────────────────────
    document.getElementById('launcher-title').textContent = `開啟 ${cfg.name}`;

    const webLink   = document.getElementById('launcher-link-web');
    const storeLink = document.getElementById('launcher-link-store');

    webLink.href = cfg.webUrl;

    let storeUrl = '';
    if (isIOS) {
      storeUrl = cfg.iosStoreUrl;
    } else {
      storeUrl = `https://play.google.com/store/apps/details?id=${cfg.androidPackage}`;
    }

    storeLink.href = storeUrl;

    // 更新說明文字讓使用者更清楚
    const storeStrong = storeLink.querySelector('strong');
    const storeSpan   = storeLink.querySelector('span');

    if (isAndroid) {
      if (storeStrong) storeStrong.textContent = '開啟 App 或前往 Google Play 📱';
      if (storeSpan)   storeSpan.textContent   = '已安裝者直接開啟，未安裝者跳至 Play Store 下載';
    } else if (isIOS) {
      if (storeStrong) storeStrong.textContent = '前往 App Store 下載或開啟 📥';
      if (storeSpan)   storeSpan.textContent   = '已安裝者可直接點擊「開啟」啟動 App';
    } else {
      if (storeStrong) storeStrong.textContent = '前往 App 商店 📥';
      if (storeSpan)   storeSpan.textContent   = '手機掃描下載或在商店搜尋 App';
    }

    // 當點擊前往商店按鈕時，嘗試喚醒 App
    storeLink.onclick = function(e) {
      if (isAndroid || isIOS) {
        e.preventDefault(); // 阻止預設開啟 Store 網頁行為
        
        // 1. 嘗試透過 Custom URL Scheme 喚醒 App
        const start = Date.now();
        const appUri = cfg.scheme;
        
        // 建立隱藏的 iframe 嘗試載入 Scheme（可避免直接跳轉失敗的報錯頁面）
        const iframe = document.createElement('iframe');
        iframe.style.display = 'none';
        iframe.src = appUri;
        document.body.appendChild(iframe);
        
        // 2000ms 後移除 iframe
        setTimeout(() => {
          if (iframe.parentNode) {
            document.body.removeChild(iframe);
          }
        }, 2000);
        
        // 2. 嘗試透過 window.location.href 輔助開啟
        window.location.href = appUri;

        // 3. 設定延遲計時器：如果 App 沒有開啟（頁面沒有失去焦點，時間差很小），則導向 App 商店
        setTimeout(() => {
          // 如果 App 有成功打開，瀏覽器會轉為背景，Date.now() - start 會被暫停，回到前台時時間差會遠大於 1500ms
          // 如果 App 未安裝或沒打開，時間差會大約等於 1500ms，此時執行導向商店
          if (Date.now() - start < 2200) {
            window.location.href = storeUrl;
          }
        }, 1500);
      }
    };

    // Show modal
    const modal = document.getElementById('app-launcher-modal');
    modal.classList.add('active');
  };

  // Close App Launcher Modal Logic
  const launcherModal = document.getElementById('app-launcher-modal');
  const closeLauncherBtn = document.getElementById('close-launcher-btn');
  const closeLauncherModal = () => launcherModal.classList.remove('active');

  closeLauncherBtn.addEventListener('click', closeLauncherModal);
  launcherModal.addEventListener('click', (e) => {
    if (e.target === launcherModal) closeLauncherModal();
  });

  // ==========================================================================
  // 10. Floating Landmark / Street / Doorplate / Coordinate Omni-Search
  // ==========================================================================
  const placeSearchContainer = document.getElementById('map-search-container');
  const placeSearchInput = document.getElementById('place-search-input');
  const placeSearchClear = document.getElementById('place-search-clear');
  const placeSearchSubmit = document.getElementById('place-search-submit');
  const placeSearchResults = document.getElementById('place-search-results');
  const placeSearchIcon = document.getElementById('place-search-icon');

  let currentPlaceCandidates = [];
  let activeCandidateIdx = -1;
  let geocodeAbortCtrl = null;

  function escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // 解析使用者直接輸入的「緯度, 經度」或「經度, 緯度」座標字串
  function parseCoordinateQuery(q) {
    const cleaned = q.trim().replace(/[()（）]/g, '');
    const m = cleaned.match(/^(-?\d{1,3}(?:\.\d+)?)\s*[,，\s]\s*(-?\d{1,3}(?:\.\d+)?)$/);
    if (!m) return null;
    let a = parseFloat(m[1]);
    let b = parseFloat(m[2]);
    if (isNaN(a) || isNaN(b)) return null;
    // 自動辨識台灣經緯度順序
    if (a >= 118 && a <= 123.5 && b >= 21 && b <= 26.5) {
      const tmp = a; a = b; b = tmp;
    }
    if (a < -90 || a > 90 || b < -180 || b > 180) return null;
    return {
      title: `座標定位 (${a.toFixed(6)}, ${b.toFixed(6)})`,
      subtitle: '直接跳轉至指定經緯度座標（可拖曳定位針微調）',
      tag: '座標定位',
      iconType: 'type-coord',
      iconCls: 'fa-crosshairs',
      lat: a,
      lng: b,
      zoom: 16
    };
  }

  // 本地即時檢索（0ms：全台高鐵／台鐵／捷運／輕軌車站 ＋ 三大平台租車據點）
  function searchLocalPlaces(q) {
    const normQ = q.trim().toLowerCase().replace(/臺/g, '台');
    if (!normQ) return [];
    const tokens = normQ.split(/\s+/);

    const transitHits = [];
    for (let i = 0; i < metroStations.length; i++) {
      const st = metroStations[i];
      const hay = `${st.label || ''} ${st.name || ''} ${st.system || ''}`.toLowerCase().replace(/臺/g, '台');
      if (tokens.every(t => hay.includes(t))) {
        let score = st.major ? 20 : 10;
        if ((st.label || '').toLowerCase().replace(/臺/g, '台') === normQ) score += 50;
        else if ((st.label || '').toLowerCase().replace(/臺/g, '台').startsWith(normQ)) score += 25;
        if (st.category === 'thsr') score += 10;
        transitHits.push({ st, score });
      }
    }
    transitHits.sort((a, b) => b.score - a.score);

    const carHits = [];
    for (let i = 0; i < allStations.length; i++) {
      const s = allStations[i];
      const hay = `${s.name || ''} ${s.address || ''} ${s.brand || ''}`.toLowerCase().replace(/臺/g, '台');
      if (tokens.every(t => hay.includes(t))) {
        const shortName = cleanStationShortName(s.name).toLowerCase().replace(/臺/g, '台');
        let score = shortName.startsWith(normQ) ? 20 : 5;
        carHits.push({ s, score });
      }
    }
    carHits.sort((a, b) => b.score - a.score);

    const results = [];
    transitHits.slice(0, 4).forEach(({ st }) => {
      const iconMap = {
        thsr: { type: 'type-thsr', icon: 'fa-train', tag: '台灣高鐵' },
        tra: { type: 'type-tra', icon: 'fa-train', tag: st.major ? '台鐵大站' : '台鐵車站' },
        mrt: { type: 'type-mrt', icon: 'fa-train-subway', tag: st.system || '捷運站' },
        lrt: { type: 'type-mrt', icon: 'fa-train-tram', tag: st.system || '輕軌站' }
      };
      const meta = iconMap[st.category] || iconMap.mrt;
      results.push({
        title: st.name,
        subtitle: `${st.system || '軌道車站'}`,
        tag: meta.tag,
        iconType: meta.type,
        iconCls: meta.icon,
        lat: st.lat,
        lng: st.lng,
        zoom: st.category === 'thsr' ? 15 : 16
      });
    });

    carHits.slice(0, 3).forEach(({ s }) => {
      const brandLabel = s.brand === 'uride' ? 'URiDE' : (s.brand === 'gosmart' ? 'GoSmart' : 'iRent');
      results.push({
        title: s.name,
        subtitle: s.address || `${brandLabel} 租車據點`,
        tag: `${brandLabel} 據點`,
        iconType: 'type-car',
        iconCls: 'fa-car-side',
        lat: s.lat,
        lng: s.lng,
        zoom: 16,
        stationKey: `${s.brand}_${s.id}`
      });
    });

    return results;
  }

  // 遠端台灣地標／路名／門牌地址雙引擎並行查詢（OpenStreetMap Nominatim ＋ ArcGIS 台灣門牌）
  async function fetchRemoteTaiwanPlaces(q, signal) {
    const trimmed = q.trim();
    if (trimmed.length < 2) return [];

    const nomUrl = `https://nominatim.openstreetmap.org/search?format=jsonv2&countrycodes=tw&limit=6&addressdetails=1&accept-language=zh-TW&q=${encodeURIComponent(trimmed)}`;
    const arcUrl = `https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates?f=json&countryCode=TWN&maxLocations=5&outFields=Match_addr,PlaceName,Place_addr,Addr_type&SingleLine=${encodeURIComponent(trimmed)}`;

    const [nomRes, arcRes] = await Promise.allSettled([
      fetch(nomUrl, { signal }).then(r => r.ok ? r.json() : []),
      fetch(arcUrl, { signal }).then(r => r.ok ? r.json() : { candidates: [] })
    ]);

    const remoteItems = [];

    if (nomRes.status === 'fulfilled' && Array.isArray(nomRes.value)) {
      nomRes.value.forEach(item => {
        const lat = parseFloat(item.lat);
        const lng = parseFloat(item.lon);
        if (isNaN(lat) || isNaN(lng)) return;
        const disp = String(item.display_name || '');
        const parts = disp.split(',').map(p => p.trim()).filter(Boolean);
        const title = item.name || parts[0] || trimmed;
        const subtitle = parts.slice(0, 4).join(' · ');
        const isRoad = item.category === 'highway' || item.class === 'highway';
        remoteItems.push({
          title: title,
          subtitle: subtitle || disp,
          tag: isRoad ? '道路 / 街廓' : '地標 / 地點',
          iconType: '',
          iconCls: isRoad ? 'fa-road' : 'fa-location-dot',
          lat: lat,
          lng: lng,
          zoom: isRoad ? 16 : 16
        });
      });
    }

    if (arcRes.status === 'fulfilled' && arcRes.value && Array.isArray(arcRes.value.candidates)) {
      arcRes.value.candidates.forEach(c => {
        const loc = c.location || {};
        const lat = parseFloat(loc.y);
        const lng = parseFloat(loc.x);
        if (isNaN(lat) || isNaN(lng)) return;
        if (lat < 21.5 || lat > 26.5 || lng < 118.0 || lng > 123.0) return;
        const attrs = c.attributes || {};
        const placeName = String(attrs.PlaceName || '').trim();
        const placeAddr = String(attrs.Place_addr || c.address || '').trim();
        const title = placeName || placeAddr.split(',')[0] || trimmed;
        remoteItems.push({
          title: title,
          subtitle: placeAddr || title,
          tag: attrs.Addr_type === 'PointAddress' || attrs.Addr_type === 'StreetAddress' ? '精準門牌' : '地標 / 地址',
          iconType: '',
          iconCls: 'fa-map-pin',
          lat: lat,
          lng: lng,
          zoom: 17
        });
      });
    }

    // 合併去重（65 公尺內且同名或相近結果不重複列出）
    const deduped = [];
    for (let i = 0; i < remoteItems.length; i++) {
      const cand = remoteItems[i];
      const isDup = deduped.some(ex => getDistance(ex.lat, ex.lng, cand.lat, cand.lng) < 65 && (ex.title === cand.title || cand.title.includes(ex.title) || ex.title.includes(cand.title)));
      if (!isDup) deduped.push(cand);
    }
    return deduped.slice(0, 7);
  }

  function buildSearchPinPopupHtml(title, subtitle, lat, lng) {
    const coordStr = `${lat.toFixed(6)}, ${lng.toFixed(6)}`;
    const nearbyCars = [];
    for (let i = 0; i < allStations.length; i++) {
      const s = allStations[i];
      if (Math.abs(s.lat - lat) > 0.006 || Math.abs(s.lng - lng) > 0.006) continue;
      const d = getDistance(lat, lng, s.lat, s.lng);
      if (d <= 550) nearbyCars.push({ station: s, dist: d });
    }
    nearbyCars.sort((a, b) => a.dist - b.dist);
    const topCars = nearbyCars.slice(0, 4);

    let nearbyHtml = '<p style="font-size: 10px; color: var(--text-muted); margin-top: 8px;">周邊 550m 內暫無觀測租車據點</p>';
    if (topCars.length > 0) {
      nearbyHtml = `
        <div style="margin-top: 8px; border-top: 1px solid var(--border-light); padding-top: 6px;">
          <strong style="color: #38bdf8; font-size: 10.5px;"><i class="fa-solid fa-car-side"></i> 周邊 550m 內最近租車點（共 ${nearbyCars.length} 站，點擊可跳轉）：</strong>
          <ul style="list-style: none; margin-top: 4px; padding-left: 2px;">
            ${topCars.map(item => {
              const s = item.station;
              const brandName = s.brand === 'uride' ? 'URiDE' : (s.brand === 'gosmart' ? 'GoSmart' : 'iRent');
              const key = `${s.brand}_${s.id}`;
              return `<li style="font-size: 10.5px; color: var(--text-secondary); margin-bottom: 3px; cursor: pointer;" onclick="focusCarStation('${escapeHtml(key)}')">• <strong style="color: #f8fafc; text-decoration: underline;">${brandName} [${escapeHtml(cleanStationShortName(s.name))}]</strong> &rarr; <strong>${Math.round(item.dist)}m</strong></li>`;
            }).join('')}
          </ul>
        </div>
      `;
    }

    const gmapsUrl = `https://www.google.com/maps/dir/?api=1&destination=${lat},${lng}`;
    return `
      <div class="custom-popup-content">
        <span class="popup-brand-badge" style="background: rgba(16, 185, 129, 0.25); color: #6ee7b7; border: 1px solid rgba(16, 185, 129, 0.55);"><i class="fa-solid fa-location-crosshairs"></i> 搜尋定位點</span>
        <h4>${escapeHtml(title)}</h4>
        ${subtitle ? `<p><i class="fa-solid fa-location-dot"></i>${escapeHtml(subtitle)}</p>` : ''}
        <div class="coord-copy-box">
          <span class="coord-copy-text">${coordStr}</span>
          <button type="button" class="copy-coord-btn" onclick="copyCoordsText('${coordStr}', this)">
            <i class="fa-regular fa-copy"></i> 複製座標
          </button>
        </div>
        <p style="font-size: 9.5px; color: var(--text-muted); margin-top: 4px;"><i class="fa-solid fa-hand-pointer"></i> 可直接拖曳綠色定位針微調精準座標</p>
        ${nearbyHtml}
        <div class="popup-action-btn-container" style="margin-top: 10px; border-top: 1px solid var(--border-light); padding-top: 8px; display: flex; gap: 6px;">
          <a class="nav-btn" style="flex: 1;" href="${gmapsUrl}" target="_blank" rel="noopener noreferrer">
            <i class="fa-solid fa-diamond-turn-right"></i> Google 導航
          </a>
          <button type="button" class="nav-btn" style="flex: 0 0 auto; width: auto; padding: 8px 10px; color: #fca5a5; border-color: rgba(248, 113, 113, 0.35);" onclick="clearSearchPin()" title="移除此定位針">
            <i class="fa-solid fa-trash-can"></i>
          </button>
        </div>
      </div>
    `;
  }

  window.copyCoordsText = function(coordStr, btnEl) {
    const done = () => {
      if (!btnEl) return;
      const orig = btnEl.innerHTML;
      btnEl.innerHTML = '<i class="fa-solid fa-check"></i> 已複製！';
      setTimeout(() => { btnEl.innerHTML = orig; }, 1600);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(coordStr).then(done).catch(() => {
        prompt('請複製以下座標：', coordStr);
      });
    } else {
      prompt('請複製以下座標：', coordStr);
    }
  };

  window.clearSearchPin = function() {
    if (searchTargetMarker) {
      map.removeLayer(searchTargetMarker);
      searchTargetMarker = null;
    }
  };

  window.focusCarStation = function(stationKey) {
    const marker = markerLookup[stationKey];
    if (!marker) return;
    if (!markerCluster.hasLayer(marker)) {
      markerCluster.addLayer(marker);
    }
    markerCluster.zoomToShowLayer(marker, () => {
      marker.openPopup();
    });
  };

  function selectPlaceCandidate(cand) {
    if (!cand) return;
    placeSearchResults.classList.remove('open');
    placeSearchInput.value = cand.title;
    placeSearchClear.style.display = 'flex';

    // 若點選的是現有共享租車據點，直接飛過去打開該據點彈窗，同時也在下方顯示座標
    if (cand.stationKey && markerLookup[cand.stationKey]) {
      window.focusCarStation(cand.stationKey);
      return;
    }

    const targetZoom = Math.max(map.getZoom(), cand.zoom || 16);
    map.flyTo([cand.lat, cand.lng], targetZoom, { duration: 1.0 });

    const pinIcon = L.divIcon({
      className: 'search-target-wrap',
      html: '<div class="search-target-pin"><div class="search-target-pulse"></div><div class="search-target-core"><i class="fa-solid fa-location-dot"></i></div></div>',
      iconSize: [32, 32],
      iconAnchor: [16, 28],
      popupAnchor: [0, -24]
    });

    if (searchTargetMarker) {
      map.removeLayer(searchTargetMarker);
    }

    searchTargetMarker = L.marker([cand.lat, cand.lng], {
      icon: pinIcon,
      draggable: true,
      zIndexOffset: 900
    }).addTo(map);

    searchTargetMarker.bindPopup(buildSearchPinPopupHtml(cand.title, cand.subtitle, cand.lat, cand.lng));
    setTimeout(() => {
      if (searchTargetMarker) searchTargetMarker.openPopup();
    }, 350);

    searchTargetMarker.on('dragend', () => {
      const pos = searchTargetMarker.getLatLng();
      searchTargetMarker.setPopupContent(
        buildSearchPinPopupHtml(`${cand.title}（已微調位置）`, '拖曳自訂精準座標點', pos.lat, pos.lng)
      );
      searchTargetMarker.openPopup();
    });
  }

  function renderPlaceDropdown(candidates, isLoadingRemote = false) {
    currentPlaceCandidates = candidates;
    activeCandidateIdx = candidates.length > 0 ? 0 : -1;

    if (candidates.length === 0 && !isLoadingRemote) {
      placeSearchResults.innerHTML = '<div class="place-search-status">找不到符合的地標、路名或座標，請嘗試加上縣市或行政區名稱</div>';
      placeSearchResults.classList.add('open');
      return;
    }

    let html = candidates.map((c, idx) => `
      <div class="place-result-item${idx === activeCandidateIdx ? ' active' : ''}" data-idx="${idx}" role="option">
        <div class="place-result-icon ${c.iconType || ''}">
          <i class="fa-solid ${c.iconCls || 'fa-location-dot'}"></i>
        </div>
        <div class="place-result-body">
          <div class="place-result-title-row">
            <span class="place-result-title">${escapeHtml(c.title)}</span>
            <span class="place-result-tag">${escapeHtml(c.tag)}</span>
          </div>
          <div class="place-result-sub">${escapeHtml(c.subtitle)}</div>
          <div class="place-result-coords">${c.lat.toFixed(5)}, ${c.lng.toFixed(5)}</div>
        </div>
      </div>
    `).join('');

    if (isLoadingRemote) {
      html += '<div class="place-search-status"><i class="fa-solid fa-spinner fa-spin"></i> 正在搜尋全台地標、路名與門牌地址...</div>';
    }

    placeSearchResults.innerHTML = html;
    placeSearchResults.classList.add('open');

    placeSearchResults.querySelectorAll('.place-result-item').forEach(el => {
      el.addEventListener('click', () => {
        const i = parseInt(el.dataset.idx, 10);
        if (!isNaN(i) && currentPlaceCandidates[i]) {
          selectPlaceCandidate(currentPlaceCandidates[i]);
        }
      });
    });
  }

  function setSearchSpinner(loading) {
    if (!placeSearchIcon) return;
    placeSearchIcon.className = loading
      ? 'fa-solid fa-spinner fa-spin map-search-leading-icon'
      : 'fa-solid fa-magnifying-glass map-search-leading-icon';
  }

  async function runOmniSearch(immediateJumpFirst = false) {
    const q = placeSearchInput.value.trim();
    if (!q) {
      placeSearchResults.classList.remove('open');
      currentPlaceCandidates = [];
      return;
    }

    if (geocodeAbortCtrl) geocodeAbortCtrl.abort();
    geocodeAbortCtrl = new AbortController();
    const signal = geocodeAbortCtrl.signal;

    const coordHit = parseCoordinateQuery(q);
    if (coordHit) {
      setSearchSpinner(false);
      if (immediateJumpFirst) {
        selectPlaceCandidate(coordHit);
      } else {
        renderPlaceDropdown([coordHit], false);
      }
      return;
    }

    const localHits = searchLocalPlaces(q);
    if (q.length >= 2) {
      setSearchSpinner(true);
      if (!immediateJumpFirst) {
        renderPlaceDropdown(localHits, true);
      }
      try {
        const remoteHits = await fetchRemoteTaiwanPlaces(q, signal);
        if (signal.aborted) return;
        setSearchSpinner(false);

        // 合併本地車站／據點與遠端地標／路名／門牌，若輸入明確地標路名而本地無完全相符則讓遠端或高分項排前面
        const combined = [...localHits];
        remoteHits.forEach(rh => {
          const dup = combined.some(ex => getDistance(ex.lat, ex.lng, rh.lat, rh.lng) < 50 && ex.title === rh.title);
          if (!dup) combined.push(rh);
        });

        if (immediateJumpFirst && combined.length > 0) {
          selectPlaceCandidate(combined[0]);
        } else {
          renderPlaceDropdown(combined, false);
        }
      } catch (err) {
        if (signal.aborted) return;
        setSearchSpinner(false);
        if (immediateJumpFirst && localHits.length > 0) {
          selectPlaceCandidate(localHits[0]);
        } else {
          renderPlaceDropdown(localHits, false);
        }
      }
    } else {
      setSearchSpinner(false);
      if (immediateJumpFirst && localHits.length > 0) {
        selectPlaceCandidate(localHits[0]);
      } else {
        renderPlaceDropdown(localHits, false);
      }
    }
  }

  const debouncedOmniSearch = debounce(() => runOmniSearch(false), 300);

  if (placeSearchInput) {
    // 防止在地圖浮動搜尋框滑動或雙擊時誤觸 Leaflet 地圖縮放拖曳
    if (placeSearchContainer && window.L && L.DomEvent) {
      L.DomEvent.disableClickPropagation(placeSearchContainer);
      L.DomEvent.disableScrollPropagation(placeSearchContainer);
    }

    placeSearchInput.addEventListener('input', () => {
      const hasVal = placeSearchInput.value.trim().length > 0;
      placeSearchClear.style.display = hasVal ? 'flex' : 'none';
      if (!hasVal) {
        if (geocodeAbortCtrl) geocodeAbortCtrl.abort();
        setSearchSpinner(false);
        placeSearchResults.classList.remove('open');
        currentPlaceCandidates = [];
        return;
      }
      // 先 0ms 顯示本地車站／座標結果，再由 300ms debounce 觸發全台地標路名查詢
      const coordHit = parseCoordinateQuery(placeSearchInput.value);
      if (coordHit) {
        renderPlaceDropdown([coordHit], false);
        return;
      }
      const localPreview = searchLocalPlaces(placeSearchInput.value);
      if (localPreview.length > 0) {
        renderPlaceDropdown(localPreview, placeSearchInput.value.trim().length >= 2);
      }
      debouncedOmniSearch();
    });

    placeSearchInput.addEventListener('focus', () => {
      if (currentPlaceCandidates.length > 0 && placeSearchInput.value.trim().length > 0) {
        placeSearchResults.classList.add('open');
      }
    });

    placeSearchInput.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' && currentPlaceCandidates.length > 0) {
        e.preventDefault();
        activeCandidateIdx = (activeCandidateIdx + 1) % currentPlaceCandidates.length;
        placeSearchResults.querySelectorAll('.place-result-item').forEach((el, i) => {
          el.classList.toggle('active', i === activeCandidateIdx);
          if (i === activeCandidateIdx) el.scrollIntoView({ block: 'nearest' });
        });
      } else if (e.key === 'ArrowUp' && currentPlaceCandidates.length > 0) {
        e.preventDefault();
        activeCandidateIdx = (activeCandidateIdx - 1 + currentPlaceCandidates.length) % currentPlaceCandidates.length;
        placeSearchResults.querySelectorAll('.place-result-item').forEach((el, i) => {
          el.classList.toggle('active', i === activeCandidateIdx);
          if (i === activeCandidateIdx) el.scrollIntoView({ block: 'nearest' });
        });
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (placeSearchResults.classList.contains('open') && activeCandidateIdx >= 0 && currentPlaceCandidates[activeCandidateIdx]) {
          selectPlaceCandidate(currentPlaceCandidates[activeCandidateIdx]);
        } else {
          runOmniSearch(true);
        }
      }
    });

    placeSearchClear.addEventListener('click', () => {
      placeSearchInput.value = '';
      placeSearchClear.style.display = 'none';
      if (geocodeAbortCtrl) geocodeAbortCtrl.abort();
      setSearchSpinner(false);
      placeSearchResults.classList.remove('open');
      currentPlaceCandidates = [];
      placeSearchInput.focus();
    });

    placeSearchSubmit.addEventListener('click', () => {
      if (placeSearchResults.classList.contains('open') && activeCandidateIdx >= 0 && currentPlaceCandidates[activeCandidateIdx]) {
        selectPlaceCandidate(currentPlaceCandidates[activeCandidateIdx]);
      } else {
        runOmniSearch(true);
      }
    });

    document.addEventListener('click', (e) => {
      if (placeSearchContainer && !placeSearchContainer.contains(e.target)) {
        placeSearchResults.classList.remove('open');
      }
    });
  }

  // Run fetching data
  loadAllData();

  // Register Service Worker for PWA (with automatic reload when updated SW activates)
  if ('serviceWorker' in navigator) {
    let refreshing = false;
    navigator.serviceWorker.addEventListener('controllerchange', () => {
      if (refreshing) return;
      refreshing = true;
      window.location.reload();
    });
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('./sw.js')
        .then(reg => {
          console.log('PWA Service Worker registered successfully on scope:', reg.scope);
          reg.update();
        })
        .catch(err => console.error('PWA Service Worker registration failed:', err));
    });
  }
});