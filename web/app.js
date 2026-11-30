
// Staging rollout marker: optimize generation, sale, and reward actions.

// Staging rollout marker: post-spin refresh optimization.

const tg = window.Telegram?.WebApp;

if (tg) {
    tg.ready();
    tg.expand();
    // Не позволяем вертикальному свайпу случайно сворачивать Mini App.
    if (typeof tg.disableVerticalSwipes === "function") {
        tg.disableVerticalSwipes();
    }
    tg.setHeaderColor("#080b10");
    tg.setBackgroundColor("#080b10");
}

// Тактильный отклик только по завершённому нажатию кнопки.
// Свайпы, прокрутка и анимация слотов не вызывают вибрацию.
function triggerTapHaptic(target) {
    if (!target || target.disabled) return;
    try {
        tg?.HapticFeedback?.impactOccurred("light");
    } catch (_) {
        // Telegram clients without HapticFeedback simply skip tactile feedback.
    }
}

document.addEventListener("click", event => {
    const target = event.target?.closest("button, [role='button']");
    if (target) triggerTapHaptic(target);
});
 
// Виброотклик при прохождении символов в анимации прокрутки номера.
let lastSlotHapticAt = 0;

function slotStepHaptic(progress) {
    const now = performance.now();
    if (now - lastSlotHapticAt < 90) return;
    lastSlotHapticAt = now;
    try {
        tg?.HapticFeedback?.impactOccurred(progress > 0.82 ? "light" : "soft");
    } catch (_) {}
}

function spinHaptic(useFree) {
    try {
        tg?.HapticFeedback?.impactOccurred(useFree ? "medium" : "heavy");
    } catch (_) {}
}

const initData = tg?.initData || "";
const headers = { "Content-Type": "application/json" };

let marketCache = [];
let marketNextCursor = null;
let marketHasMore = false;
let marketLoadingMore = false;
let collectionCache = [];
let regionPickerOptions = [];
let regionPickerPendingCode = null;
let collectionSelectMode = false;
const selectedCollectionIds = new Set();

if (initData) {
    headers.Authorization = "tma " + initData;
}

const $ = id => document.getElementById(id);

async function api(path, options = {}) {
    const res = await fetch(path, {
        ...options,
        headers: { ...headers, ...(options.headers || {}) }
    });

    const data = await res.json().catch(() => ({
        detail: "Server error"
    }));

    if (!res.ok) {
        throw new Error(data.detail || "Request failed");
    }

    return data;
}

function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, c => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;"
    }[c]));
}

function formatRubles(value) {
    const amount = Math.floor(Math.abs(Number(value) || 0));
    const lastTwo = amount % 100;
    const last = amount % 10;
    const word = lastTwo >= 11 && lastTwo <= 14 ? "рублей"
        : last === 1 ? "рубль"
        : last >= 2 && last <= 4 ? "рубля"
        : "рублей";
    return amount.toLocaleString("ru-RU") + " " + word;
}

const plateLetters = "АВЕКМНОРСТУХ";
const plateDigits = "0123456789";

const rarityColors = {
    Common: "#b9c3d0",
    Uncommon: "#36d477",
    Rare: "#3294ff",
    Epic: "#ae63ff",
    Legendary: "#ffc247",
};

const rarityNames = {
    Common: "ОБЫЧНЫЙ",
    Uncommon: "НЕОБЫЧНЫЙ",
    Rare: "РЕДКИЙ",
    Epic: "ЭПИЧЕСКИЙ",
    Legendary: "ЛЕГЕНДАРНЫЙ",
    Mythic: "ЛЕГЕНДАРНЫЙ"
};

function setRarityEffect(rarity) {
    const plate = $("plate");
    const rarityLabel = $("rarity");
    const color = rarityColors[rarity] || rarityColors.Common;

    if (!plate || !rarityLabel) return;

    plate.style.setProperty("--rarity-color", color);
    plate.dataset.rarity = rarity;

    if (typeof plate.animate === "function") {
        plate.animate(
            [{ transform: "scale(1)" }, { transform: "scale(1.015)" }, { transform: "scale(1)" }],
            { duration: 420, easing: "ease-out" }
        );
    }

    rarityLabel.style.color = color;
    rarityLabel.classList.remove(
        "rarity-reveal-common", "rarity-reveal-uncommon", "rarity-reveal-rare",
        "rarity-reveal-epic", "rarity-reveal-legendary"
    );
    const rarityClass = ["Common", "Uncommon", "Rare", "Epic", "Legendary"].includes(rarity)
        ? rarity.toLowerCase() : "common";
    rarityLabel.classList.add("rarity-reveal-" + rarityClass);
    rarityLabel.textContent = rarityNames[rarity] || rarity.toUpperCase();
}

function renderTags(tags) {
    if (!Array.isArray(tags) || tags.length === 0) {
        return "";
    }

    return `
        <div class="plate-tags">
            ${tags.map(tag => `
                <span class="plate-tag">${escapeHtml(tag)}</span>
            `).join("")}
        </div>
    `;
}

function randomSymbol(finalChar) {
    const alphabet = plateLetters.includes(finalChar)
        ? plateLetters
        : plateDigits;

    return alphabet[Math.floor(Math.random() * alphabet.length)];
}

function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

async function rollSlot(element, finalChar, options = {}) {
    const duration = options.duration || 2600;
    const delay = options.delay || 0;
    const fontSize = parseFloat(getComputedStyle(element).fontSize) || 36;
    const symbolHeight = fontSize;

    const strip = document.createElement("span");
    strip.className = "slot-strip";

    const windowElement = document.createElement("span");
    windowElement.className = "slot-window";
    windowElement.style.height = `${symbolHeight}px`;
    windowElement.style.overflow = "hidden";

    const totalSymbols = options.totalSymbols || 10;
    const reelSymbols = Array.isArray(options.symbols) ? options.symbols : [];
    for (let i = 0; i < totalSymbols; i++) {
        const symbol = document.createElement("span");
        symbol.className = "slot-symbol";
        symbol.textContent = reelSymbols[i] || randomSymbol(finalChar);
        symbol.style.height = `${symbolHeight}px`;
        symbol.style.flexBasis = `${symbolHeight}px`;
        strip.appendChild(symbol);
    }

    const finalSymbol = document.createElement("span");
    finalSymbol.className = "slot-symbol";
    finalSymbol.textContent = finalChar;
    finalSymbol.style.height = `${symbolHeight}px`;
    finalSymbol.style.flexBasis = `${symbolHeight}px`;
    strip.appendChild(finalSymbol);

    windowElement.appendChild(strip);
    element.replaceChildren(windowElement);
    strip.style.transform = "translate3d(0, 0, 0)";
    strip.style.willChange = "transform";

    if (delay) await sleep(delay);

    const distance = totalSymbols * symbolHeight;
    const start = performance.now();
    let lastCrossedSymbol = 0;

    await new Promise(resolve => {
        function frame(now) {
            const elapsed = Math.min(1, (now - start) / duration);
            const fastPhaseEnd = 0.62;
            const fastDistance = 0.78;
            let progress;

            if (elapsed <= fastPhaseEnd) {
                progress = (elapsed / fastPhaseEnd) * fastDistance;
            } else {
                const brakeProgress = (elapsed - fastPhaseEnd) / (1 - fastPhaseEnd);
                progress = fastDistance + (1 - fastDistance) *
                    (1 - Math.pow(1 - brakeProgress, 3));
            }

            strip.style.transform = `translate3d(0, -${distance * progress}px, 0)`;

            const crossedSymbol = Math.min(
                totalSymbols,
                Math.floor(progress * totalSymbols + 0.0001)
            );
            if (crossedSymbol > lastCrossedSymbol) {
                slotStepHaptic(elapsed);
                lastCrossedSymbol = crossedSymbol;
            }

            if (elapsed < 1) {
                requestAnimationFrame(frame);
            } else {
                strip.style.transform = `translate3d(0, -${distance}px, 0)`;
                resolve();
            }
        }
        requestAnimationFrame(frame);
    });

    strip.style.willChange = "auto";
    element.textContent = finalChar;
}

function chooseSpinMood() {
    const roll = Math.random();
    if (roll < 0.01) return "cinematic";
    if (roll < 0.07) return "showtime";
    if (roll < 0.25) return "suspense";
    return "normal";
}

function buildSuspenseReels(mainChars, regionChars = [], totalSymbols = 23) {
    const reels = mainChars.map(char =>
        Array.from({ length: totalSymbols }, () => randomSymbol(char))
    );
    const letterPositions = [0, 4, 5];
    const digitPositions = [1, 2, 3];
    const teaserPatterns = [
        ["АМР", "777"], ["ЕКХ", "007"], ["ААА", "123"],
        ["МММ", "888"], ["ХАМ", "999"], ["ООО", "777"],
        ["ССС", "555"], ["ВВВ", "111"], ["КОО", "789"],
        ["АКР", "222"], ["ВКР", "333"], ["ВАУ", "666"],
        ["ХЕР", "004"], ["ВКО", "004"], ["ААА", "121"],
        ["МММ", "232"], ["ККК", "343"], ["ООО", "454"],
        ["РРР", "565"], ["ССС", "676"], ["ХХХ", "787"],
        ["ТТТ", "898"], ["АВТ", "909"], ["КРК", "101"],
        ["ВОР", "212"], ["АЕК", "321"], ["МРТ", "987"],
        ["ЕКХ", "789"], ["АМР", "001"], ["ВВВ", "700"]
    ];
    const teaserIndexes = [3, 7, 11, 15, 19, 21, 22];
    teaserIndexes.forEach((symbolIndex, teaserIndex) => {
        const [letters, digits] = teaserPatterns[
            Math.floor(Math.random() * teaserPatterns.length)
        ];
        letterPositions.forEach((position, index) => {
            if (reels[position]) reels[position][symbolIndex] = letters[index];
        });
        digitPositions.forEach((position, index) => {
            if (reels[position]) reels[position][symbolIndex] = digits[index];
        });
    });

    // Иногда на барабанах номера мелькает именно тот код региона,
    // который уже выпал. Это визуальная подсказка, а не изменение результата.
    const regionDigits = Array.from(regionChars || []).filter(char => /[0-9]/.test(char));
    if (regionDigits.length) {
        [2, 6, 10, 14, 18].forEach((symbolIndex, echoIndex) => {
            const echoed = [
                regionDigits[0],
                regionDigits[1] || regionDigits[0],
                regionDigits[2] || regionDigits[0]
            ];
            digitPositions.forEach((position, digitIndex) => {
                if (reels[position]?.[symbolIndex] !== undefined) {
                    reels[position][symbolIndex] = echoed[digitIndex];
                }
            });
        });
    }

    // Несколько почти собранных сочетаний создают эффект «чуть-чуть не хватило».
    [5, 9, 13, 17].forEach(symbolIndex => {
        const [letters, digits] = teaserPatterns[
            Math.floor(Math.random() * teaserPatterns.length)
        ];
        const miss = Math.floor(Math.random() * 3);
        letterPositions.forEach((position, index) => {
            if (reels[position]) {
                reels[position][symbolIndex] = index === miss
                    ? randomSymbol("А") : letters[index];
            }
        });
        digitPositions.forEach((position, index) => {
            if (reels[position]) {
                reels[position][symbolIndex] = index === miss
                    ? randomSymbol("0") : digits[index];
            }
        });
    });

    return reels;
}

function isBeautifulPlate(number) {
    const main = String(number).trim().split(/\s+/)[0] || "";
    const digits = main.replace(/[А-ЯЁ]/g, "");
    if (digits.length < 3) return false;

    if (/^(\d)\1+$/.test(digits)) return true;
    if (/012|123|234|345|456|567|678|789|987|876|765|654|543|432|321|210/.test(digits)) return true;
    if (digits.length >= 4 && digits === digits.split("").reverse().join("")) return true;
    return false;
}

async function animatePlate(finalPlate, rarity, mood = "normal") {
    const main = document.querySelector(".plate-main");
    const region = document.querySelector(".region-code");
    const plate = $("plate");
    if (!main || !region) return;

    if (plate) {
        plate.classList.remove("spin-reveal", "spin-active", "spin-rarity-common", "spin-rarity-uncommon", "spin-rarity-rare", "spin-rarity-epic", "spin-rarity-legendary");
        void plate.offsetWidth;
        plate.classList.add("spin-active");
    }

    const parts = finalPlate.trim().split(/\s+/);
    const mainChars = Array.from(parts[0] || "");
    const regionChars = Array.from(parts[1] || "77");

    const mainSlots = mainChars.map(() => {
        const slot = document.createElement("span");
        slot.className = "slot-cell";
        return slot;
    });
    const regionSlots = regionChars.map(() => {
        const slot = document.createElement("span");
        slot.className = "slot-cell";
        return slot;
    });

    main.replaceChildren(...mainSlots);
    region.replaceChildren(...regionSlots);

    // Сначала останавливается регион.
    await Promise.all(regionSlots.map((slot, index) =>
        rollSlot(slot, regionChars[index], { duration: 1800, totalSymbols: 19 })
    ));

    const rarityLevel = {
        Common: 0, Uncommon: 1, Rare: 2, Epic: 3, Legendary: 4, Mythic: 4
    }[rarity] ?? 0;

    const moodScale = mood === "cinematic" ? 1.12
        : mood === "showtime" ? 1.08
        : mood === "suspense" ? 1.04 : 1;
    const baseDuration = (2200 + rarityLevel * 140) * moodScale;
    const stopInterval = (260 + rarityLevel * 25) * moodScale;
    const regularDurations = mainSlots.map((_, index) =>
        baseDuration + index * stopInterval
    );
    const latestRegularStop = Math.max(...regularDurations);

    // Два разных случайных разряда выбираются при каждом спине.
    const lateIndexes = [];
    while (lateIndexes.length < Math.min(2, mainSlots.length)) {
        const candidate = Math.floor(Math.random() * mainSlots.length);
        if (!lateIndexes.includes(candidate)) lateIndexes.push(candidate);
    }
    const moodPause = mood === "cinematic" ? 900
        : mood === "showtime" ? 600
        : mood === "suspense" ? 320 : 0;
    const beautiful = isBeautifulPlate(finalPlate);
    if (plate) {
        plate.classList.remove("spin-mood-suspense", "spin-mood-showtime", "spin-mood-cinematic", "spin-beautiful");
        if (mood !== "normal") plate.classList.add("spin-mood-" + mood);
        if (beautiful) plate.classList.add("spin-beautiful");
    }
    const lateDurations = new Map([
        [lateIndexes[0], latestRegularStop + 1900 + rarityLevel * 180],
        [lateIndexes[1], latestRegularStop + 3400 + rarityLevel * 220]
    ]);

    // В барабанах чаще мелькают красивые серии и популярные буквенные сочетания.
    // Это только визуальные «тизеры»: итоговый номер и шансы генерации не меняются.
    const suspenseReels = buildSuspenseReels(mainChars, regionChars, 23);
    await Promise.all(mainSlots.map((slot, index) => {
        const isLateStop = lateDurations.has(index);
        const originalDuration = lateDurations.get(index) || regularDurations[index];
        // Обычные барабаны ускоряем на 20%, последние два — лишь на 15%,
        // чтобы сохранить выразительное замедление перед остановкой.
        return rollSlot(slot, mainChars[index], {
            duration: originalDuration * (isLateStop ? 0.85 : 0.8),
            delay: index === lateIndexes[1] ? moodPause : 0,
            totalSymbols: 23,
            symbols: suspenseReels[index]
        });
    }));

    setRarityEffect(rarity);
    const rarityClass = "spin-rarity-" + (["Common", "Uncommon", "Rare", "Epic", "Legendary"].includes(rarity) ? rarity.toLowerCase() : "common");
    if (plate) {
        plate.classList.remove("spin-active");
        plate.classList.add("spin-reveal", rarityClass);
        plate.classList.remove("spin-mood-suspense", "spin-mood-showtime", "spin-mood-cinematic", "spin-beautiful");
        if (mood === "cinematic" || beautiful) {
            try { tg?.HapticFeedback?.notificationOccurred("success"); } catch (_) {}
        }
    }
    const revealDuration = rarity === "Legendary" ? 2600
        : rarity === "Epic" ? 2100
        : rarity === "Rare" ? 1250
        : rarity === "Uncommon" ? 950 : 750;
    // Возвращаем кнопку генерации на секунду раньше после раскрытия номера.
    await sleep(Math.max(0, Math.max(
        revealDuration,
        mood === "cinematic" ? 1050 : mood === "showtime" ? 850 : 650
    ) - 1500));
    if (plate) plate.classList.remove("spin-reveal", rarityClass);
}

// =========================================================
// БЕСПЛАТНЫЕ ПРОКРУТКИ
// =========================================================

let freeSpinTimer = null;
let freeSpinSeconds = 0;
let bonusSpinProgress = 0;
let bonusSpinsPending = 0;
let legendarySpinsPending = 0;
let currentCoins = 0;
let collectionSlots = 10;
let rescueFundSeconds = 0;
let rescueFundEligible = false;
function renderRescueFund(me) {
    const root = $("rescue-fund");
    if (!root) return;
    rescueFundEligible = Number(me.coins || 0) < 1000 && Number(me.collection_count || 0) === 0;
    rescueFundSeconds = Number(me.rescue_fund_seconds || 0);
    root.hidden = !rescueFundEligible;
    updateRescueFundButton();
}
function updateRescueFundButton() {
    const button = $("rescue-fund-button");
    const note = $("rescue-fund-note");
    if (!button || !note || !rescueFundEligible) return;
    button.disabled = rescueFundSeconds > 0;
    button.textContent = rescueFundSeconds > 0 ? "Повтор через " + Math.floor(rescueFundSeconds / 60) + ":" + String(rescueFundSeconds % 60).padStart(2, "0") : "Получить 1 000 монет";
    note.textContent = rescueFundSeconds > 0 ? "Помощь доступна раз в 3 минуты" : "Нет денег на спин и номеров для продажи";
}
async function claimRescueFund() {
    const button = $("rescue-fund-button");
    if (!button || button.disabled) return;
    button.disabled = true;
    try {
        await api("/api/rescue-fund/claim", { method: "POST" });
        await refresh();
    } catch (e) {
        alert(e.message);
        await refresh().catch(() => {});
    }
}
document.addEventListener("click", event => {
    if (event.target?.closest("#rescue-fund-button")) claimRescueFund();
});

let spinInProgress = false;
let preferredRegionCode = null;

function updateSpinAvailability() {
    const button = $("spin");
    if (!button) return;
    const legendaryReady = legendarySpinsPending > 0;
    const spinPrice = preferredRegionCode ? 10000 : 1000;
    const insufficient = currentCoins < spinPrice;
    button.classList.toggle("is-legendary-ready", legendaryReady);
    button.disabled = spinInProgress || (!legendaryReady && insufficient);
    button.innerHTML = legendaryReady
        ? '<span class="legendary-spin-spark">✦</span><span class="legendary-spin-copy"><b>ЛЕГЕНДАРНЫЙ СПИН</b><small>НАЖМИ, ЧТОБЫ ЗАПУСТИТЬ</small></span><span class="legendary-spin-arrow">↗</span>'
        : insufficient ? "1 СПИН — " + spinPrice.toLocaleString("ru-RU") + "₽" : 'ГЕНЕРИРОВАТЬ <span>↗</span>';
}

function updateFreeSpinTimer() {
    if (rescueFundSeconds > 0) { rescueFundSeconds = Math.max(0, rescueFundSeconds - 1); updateRescueFundButton(); }
    const button = $("free-spin-button");
    if (!button) return;

    if (spinInProgress) {
        button.disabled = true;
        return;
    }

    const bonusPending = Number(bonusSpinsPending || 0);
    const bonusProgress = Number(bonusSpinProgress || 0);
    const dailyReady = freeSpinSeconds <= 0;
    const available = bonusPending + (dailyReady ? 1 : 0);

    if (available > 0) {
        button.textContent = available > 1
            ? `🎁 ЗАБРАТЬ ${available} БЕСПЛАТНЫХ СПИНА`
            : (bonusPending > 0
                ? "🎰 БОНУСНЫЙ СПИН ГОТОВ"
                : "🎁 БЕСПЛАТНЫЙ СПИН");
        button.disabled = false;
        return;
    }

    button.disabled = true;
    const hours = Math.floor(freeSpinSeconds / 3600);
    const minutes = Math.floor((freeSpinSeconds % 3600) / 60);
    const seconds = freeSpinSeconds % 60;
    button.textContent = `🎁 ${bonusProgress}/20 · ${hours}ч ${minutes}м ${seconds}с`;
    freeSpinSeconds = Math.max(0, freeSpinSeconds - 1);
}


// =========================================================
// МИНИАТЮРА НОМЕРА
// =========================================================

function createMiniPlate(number, rarity = "Common") {
    const parts = String(number).split(" ");
    const main = parts[0] || "";
    const region = parts[1] || "";

    return `
        <div class="mini-plate" data-rarity="${escapeHtml(rarity)}">
            <div class="mini-plate-main">${escapeHtml(main)}</div>
            <div class="mini-plate-region">
                <div class="mini-region-code">${escapeHtml(region)}</div>
                <div class="mini-region-country">RUS</div>
                <div class="mini-region-flag">
                    <span></span><span></span><span></span>
                </div>
            </div>
        </div>
    `;
}


// =========================================================
// ФИЛЬТРЫ И ИЗБРАННОЕ РЫНКА
// =========================================================

function formatAuctionTime(seconds) {
    const value = Math.max(0, Number(seconds || 0));
    const hours = Math.floor(value / 3600);
    const minutes = Math.floor((value % 3600) / 60);
    const secs = value % 60;
    return hours > 0
        ? `${hours}ч ${String(minutes).padStart(2, "0")}м`
        : `${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function renderMarket() {
    const root = $("market-items");
    if (!root) return;

    const query = ($("market-search")?.value || "").trim().toLowerCase();
    const rarity = $("market-rarity")?.value || "all";
    const sort = $("market-sort")?.value || "newest";
    const auctionsOnly = $("market-auctions-toggle")?.getAttribute("aria-pressed") === "true";

    let rows = marketCache.filter(p => {
        if (auctionsOnly && p.listing_type !== "auction") return false;
        const matchesSearch = !query ||
            String(p.number).toLowerCase().includes(query) ||
            String(p.rarity_ru || p.rarity).toLowerCase().includes(query) ||
            (p.tags || []).some(tag => String(tag).toLowerCase().includes(query));
        const matchesRarity = rarity === "all" || p.rarity === rarity || (rarity === "Legendary" && p.rarity === "Mythic");
        return matchesSearch && matchesRarity;
    });

    if (sort === "cheap") rows.sort((a,b) => a.price - b.price);
    if (sort === "expensive") rows.sort((a,b) => b.price - a.price);
    if (sort === "rarity") {
        const rank = {Common:0,Uncommon:1,Rare:2,Epic:3,Legendary:4,Mythic:4};
        rows.sort((a,b) => (rank[b.rarity] || 0) - (rank[a.rarity] || 0));
    }

    const count = $("market-count");
    if (count) count.textContent = "Показано " + rows.length + (marketHasMore ? "+" : "") + " предложений";
    const loadMore = $("market-load-more");
    if (loadMore) {
        loadMore.hidden = !marketHasMore;
        loadMore.disabled = marketLoadingMore;
        loadMore.textContent = marketLoadingMore ? "ЗАГРУЗКА..." : "ПОКАЗАТЬ ЕЩЁ";
    }

    root.innerHTML = rows.length
        ? rows.map(p => {
            const auction = p.listing_type === "auction";
            const timeLabel = p.auction_started ? "До конца" : "Первая ставка за";
            return `
                <div class="item market-item ${auction ? "market-auction-item" : ""}">
                    <div class="market-item-info">
                        <div class="market-plate-wrap">${createMiniPlate(p.number, p.rarity)}</div>
                        <div class="market-meta">
                            <span class="market-rarity" data-rarity="${escapeHtml(p.rarity)}">${escapeHtml(rarityNames[p.rarity] || p.rarity)}</span>
                            <button type="button" class="collection-details-button market-details-button" data-market-details="${p.listing_id}">ПОДРОБНЕЕ <span>↗</span></button>
                            ${auction ? `
                                <div class="auction-market-info">
                                    <b>🔨 АУКЦИОН</b>
                                    <span>${p.bid_count} ставок · ${timeLabel}: <strong data-auction-countdown="${Number(p.auction_seconds_left || 0)}">${formatAuctionTime(p.auction_seconds_left)}</strong></span>
                                    ${p.my_max_bid ? `<small>${p.my_is_leading ? "Вы лидируете" : p.my_auto_bid ? "Вас перебили · автоставка" : "Вас перебили"} · лимит ${formatRubles(p.my_max_bid)}</small>` : ""}
                                    ${p.bid_history?.length ? `<small>История ставок: ${p.bid_history.slice().reverse().map(bid => formatRubles(bid.amount)).join(" · ")}</small>` : ""}
                                </div>` : ""}
                        </div>
                    </div>
                    <div class="market-price">
                        <strong>${auction ? "Текущая ставка" : "Цена"}: ${formatRubles(p.price)}</strong>
                        ${p.is_mine
                            ? `<button class="market-action cancel" data-cancel-listing="${p.listing_id}" ${auction && p.bid_count > 0 ? "disabled title='Нельзя снять после первой ставки'" : ""}>${auction ? "СНЯТЬ АУКЦИОН" : "СНЯТЬ"}</button>`
                            : auction
                                ? `<button class="market-action" data-auction-bid="${p.listing_id}">СДЕЛАТЬ СТАВКУ</button>
                                   <button class="market-action" data-auction-auto="${p.listing_id}">АВТОСТАВКА</button>`
                                : `<button class="market-action" data-buy-listing="${p.listing_id}">КУПИТЬ</button>`}
                    </div>
                </div>
            `;
        }).join("")
        : '<div class="empty">Ничего не найдено. Измени фильтры или поисковый запрос.</div>';
}

async function loadMoreMarket() {
    if (marketLoadingMore || !marketHasMore || !marketNextCursor) return;
    marketLoadingMore = true;
    renderMarket();
    try {
        const page = await api(`/api/market?limit=30&before_id=${encodeURIComponent(marketNextCursor)}`);
        marketCache = marketCache.concat(page.items || []);
        marketNextCursor = page.next_cursor || null;
        marketHasMore = Boolean(page.has_more);
    } catch (error) {
        alert(error.message || "Не удалось загрузить объявления.");
    } finally {
        marketLoadingMore = false;
        renderMarket();
    }
}

$("market-load-more")?.addEventListener("click", loadMoreMarket);

$("market-items")?.addEventListener("click", event => {
    const button = event.target.closest("[data-market-details]");
    if (button) openMarketPlateDetails(Number(button.dataset.marketDetails));
});

function openMarketPlateDetails(listingId) {
    const plate = marketCache.find(item => Number(item.listing_id) === Number(listingId));
    if (!plate) return;
    const overlay = document.createElement("div");
    overlay.className = "plate-details-overlay";
    overlay.innerHTML = `
        <section class="plate-details-modal" role="dialog" aria-modal="true" aria-labelledby="market-plate-details-title">
            <button type="button" class="plate-details-close" aria-label="Закрыть">×</button>
            <h3 id="market-plate-details-title">Информация о номере</h3>
            ${createMiniPlate(plate.number, plate.rarity)}
            <div class="plate-details-rarity">${escapeHtml(rarityNames[plate.rarity] || plate.rarity)}</div>
            <div class="plate-details-value">Оценка: <strong>${formatRubles(plate.market_value || 0)}</strong></div>
            <div class="plate-details-section-title">Особенности номера</div>
            ${Array.isArray(plate.tags) && plate.tags.length
                ? `<div class="plate-details-tags">${plate.tags.map(tag => `<span class="plate-details-tag">${escapeHtml(tag)}</span>`).join("")}</div>`
                : '<p class="plate-details-empty">Для этого номера пока нет дополнительных особенностей.</p>'}
        </section>`;
    const close = () => overlay.remove();
    overlay.addEventListener("click", event => {
        if (event.target === overlay || event.target.closest(".plate-details-close")) close();
    });
    document.addEventListener("keydown", function onEscape(event) {
        if (event.key === "Escape" && document.body.contains(overlay)) {
            close();
            document.removeEventListener("keydown", onEscape);
        }
    });
    document.body.appendChild(overlay);
    overlay.querySelector(".plate-details-close")?.focus();
}
setInterval(() => {
    document.querySelectorAll("[data-auction-countdown]").forEach(node => {
        const next = Math.max(0, Number(node.dataset.auctionCountdown || 0) - 1);
        node.dataset.auctionCountdown = String(next);
        node.textContent = formatAuctionTime(next);
    });
}, 1000);


function updateMarketFilterIndicator() {
    const indicator = $("market-filter-indicator");
    if (!indicator) return;
    const active = Boolean(($("market-search")?.value || "").trim()) ||
        ($("market-rarity")?.value || "all") !== "all" ||
        ($("market-sort")?.value || "newest") !== "newest";
    indicator.hidden = !active;
}

$("market-auctions-toggle")?.addEventListener("click", () => {
    const button = $("market-auctions-toggle");
    if (!button) return;
    const active = button.getAttribute("aria-pressed") === "true";
    button.setAttribute("aria-pressed", String(!active));
    button.classList.toggle("is-active", !active);
    renderMarket();
});

$("market-filter-toggle")?.addEventListener("click", () => {
    const button = $("market-filter-toggle");
    const panel = $("market-filter-panel");
    if (!button || !panel) return;
    const expanded = button.getAttribute("aria-expanded") === "true";
    button.setAttribute("aria-expanded", String(!expanded));
    panel.hidden = expanded;
    button.classList.toggle("is-open", !expanded);
});

["market-search", "market-rarity", "market-sort"].forEach(id => {
    $(id)?.addEventListener("input", () => {
        renderMarket();
        updateMarketFilterIndicator();
    });
    $(id)?.addEventListener("change", () => {
        renderMarket();
        updateMarketFilterIndicator();
    });
});
updateMarketFilterIndicator();

// =========================================================
// ДЕЙСТВИЯ НА РЫНКЕ
// =========================================================

async function marketAction(action, listingId) {
    try {
        await api(`/api/market/${listingId}/${action}`, {
            method: "POST"
        });

        await refresh();
    } catch (e) {
        alert(e.message);
    }
}

function askMarketListing(plate) {
    const estimatedValue = Number(plate?.market_value || 0);
    const minAuctionPrice = Math.max(100, Math.ceil(estimatedValue * 0.5 / 50) * 50);
    return new Promise(resolve => {
        let value = "";
        let listingType = "fixed";
        const overlay = document.createElement("div");
        overlay.className = "price-keypad-overlay";
        const finish = result => {
            overlay.remove();
            resolve(result);
        };
        const showPricePad = () => {
            overlay.innerHTML = `
                <div class="price-keypad">
                    <div class="price-keypad-title">${listingType === "auction" ? "СТАРТОВАЯ ЦЕНА АУКЦИОНА" : "ЦЕНА НОМЕРА"}</div>
                    ${listingType === "auction" ? `<p class="auction-bid-note">Минимальная цена для этого номера: <strong>${formatRubles(minAuctionPrice)}</strong> (50% оценки ${formatRubles(estimatedValue)}). Это правило действует и для легендарных номеров.</p>` : ""}
                    <div class="price-keypad-display">${formatRubles(0)}</div>
                    <div class="price-keypad-grid">
                        ${[1,2,3,4,5,6,7,8,9].map(n => `<button type="button" data-digit="${n}">${n}</button>`).join("")}
                        <button type="button" class="keypad-clear" data-clear="1">⌫</button>
                        <button type="button" data-digit="0">0</button>
                    </div>
                    <button type="button" class="price-keypad-submit" data-submit="1">${listingType === "auction" ? "ВЫСТАВИТЬ НА АУКЦИОН" : "ВЫСТАВИТЬ НА ПРОДАЖУ"}</button>
                </div>`;
        };
        overlay.innerHTML = `
            <div class="price-keypad">
                <div class="price-keypad-title">КАК ВЫСТАВИТЬ НОМЕР?</div>
                <button type="button" class="price-keypad-submit" data-type="fixed">💰 ФИКСИРОВАННАЯ ЦЕНА</button>
                <button type="button" class="price-keypad-submit" data-type="auction">🔨 АУКЦИОН</button>
            </div>`;
        overlay.addEventListener("click", event => {
            if (event.target === overlay || event.target.closest("[data-cancel]")) {
                finish(null);
                return;
            }
            const typeButton = event.target.closest("[data-type]");
            if (typeButton) {
                listingType = typeButton.dataset.type;
                showPricePad();
                return;
            }
            const digit = event.target.closest("[data-digit]");
            if (digit) {
                if (value.length < 8) value += digit.dataset.digit;
                overlay.querySelector(".price-keypad-display").textContent = formatRubles(value || 0);
            }
            if (event.target.closest("[data-clear]")) {
                value = value.slice(0, -1);
                overlay.querySelector(".price-keypad-display").textContent = formatRubles(value || 0);
            }
            if (event.target.closest("[data-submit]")) {
                const price = Number(value);
                if (Number.isInteger(price) && price >= (listingType === "auction" ? minAuctionPrice : 1) && price <= 10000000) {
                    finish({ price, listing_type: listingType });
                }
            }
        });
        document.body.appendChild(overlay);
    });
}

async function askAuctionBid(listingId, autoBid) {
    const listing = marketCache.find(item => Number(item.listing_id) === Number(listingId));
    if (!listing) return;
    const nextStep = Math.max(1, Math.ceil(Number(listing.price) * 0.05));
    const minBid = listing.bid_count
        ? Math.max(Number(listing.price) + nextStep, Number(listing.my_max_bid || 0) + 1)
        : Number(listing.price);
    const entered = await new Promise(resolve => {
        const overlay = document.createElement("div");
        overlay.className = "price-keypad-overlay";
        overlay.innerHTML = `
            <section class="price-keypad auction-bid-modal" role="dialog" aria-modal="true" aria-labelledby="auction-bid-title">
                <div class="price-keypad-title" id="auction-bid-title">${autoBid ? "АВТОСТАВКА" : "СЛЕДУЮЩАЯ СТАВКА"}</div>
                <p class="auction-bid-note">${autoBid ? "Укажи максимальную сумму. Система будет автоматически повышать твою ставку минимальным шагом 5%, не превышая лимит." : "Укажи сумму своей ставки. Если тебя перебьют, зарезервированные деньги сразу вернутся на баланс."}</p>
                <label class="auction-bid-label" for="auction-bid-amount">Сумма, ₽ · минимум ${formatRubles(minBid)}</label>
                <input id="auction-bid-amount" class="auction-bid-input" type="number" inputmode="numeric" min="${minBid}" max="10000000000" step="1" value="${minBid}">
                <button type="button" class="price-keypad-submit" data-submit-auction-bid="1">ПОДТВЕРДИТЬ СТАВКУ</button>
                <button type="button" class="keypad-cancel" data-cancel-auction-bid="1">ОТМЕНА</button>
            </section>`;
        const input = overlay.querySelector("#auction-bid-amount");
        const finish = value => {
            overlay.remove();
            resolve(value);
        };
        overlay.addEventListener("click", event => {
            if (event.target === overlay || event.target.closest("[data-cancel-auction-bid]")) finish(null);
            if (event.target.closest("[data-submit-auction-bid]")) finish(input.value);
        });
        document.body.appendChild(overlay);
        input?.focus();
        input?.select();
    });
    if (entered === null) return;
    const amount = Number(entered);
    if (!Number.isSafeInteger(amount) || amount < minBid || amount > 10000000000) {
        alert("Укажи корректную сумму не меньше минимальной ставки.");
        return;
    }
    try {
        await api(`/api/market/${listingId}/bid`, {
            method: "POST",
            body: JSON.stringify({ max_bid: amount, auto_bid: Boolean(autoBid) })
        });
        await refresh();
    } catch (error) {
        alert(error.message);
    }
}

async function listPlate(plateId) {
    const plate = collectionCache.find(item => Number(item.id) === Number(plateId));
    if (!plate) return;
    const listing = await askMarketListing(plate);
    if (!listing) return;
    try {
        await api("/api/market/list", {
            method: "POST",
            body: JSON.stringify({ plate_id: plateId, ...listing })
        });
        await refresh();
    } catch (e) {
        alert(e.message);
    }
}

// Кнопки коллекции
function confirmQuickSell(plate) {
    return new Promise(resolve => {
        const overlay = document.createElement("div");
        overlay.className = "plate-details-overlay quick-sell-confirm-overlay";
        const finish = result => {
            overlay.remove();
            document.removeEventListener("keydown", onEscape);
            resolve(result);
        };
        const onEscape = event => {
            if (event.key === "Escape") finish(false);
        };
        overlay.innerHTML = `
            <section class="plate-details-modal quick-sell-confirm-modal" role="dialog" aria-modal="true" aria-labelledby="quick-sell-confirm-title">
                <button type="button" class="plate-details-close" data-cancel aria-label="Закрыть">×</button>
                <div class="quick-sell-confirm-icon">💰</div>
                <h3 id="quick-sell-confirm-title">ПРОДАТЬ НОМЕР?</h3>
                ${createMiniPlate(plate.number, plate.rarity)}
                <p class="quick-sell-confirm-text">Номер будет удалён из коллекции, а на баланс поступит:</p>
                <div class="quick-sell-confirm-price">${formatRubles(plate.quick_sell_price || 0)}</div>
                <div class="quick-sell-confirm-actions">
                    <button type="button" class="quick-sell-confirm-cancel" data-cancel>ОТМЕНА</button>
                    <button type="button" class="quick-sell-confirm-submit" data-confirm>ПРОДАТЬ</button>
                </div>
            </section>`;
        overlay.addEventListener("click", event => {
            if (event.target === overlay || event.target.closest("[data-cancel]")) finish(false);
            if (event.target.closest("[data-confirm]")) finish(true);
        });
        document.addEventListener("keydown", onEscape);
        document.body.appendChild(overlay);
        overlay.querySelector("[data-confirm]")?.focus();
    });
}

async function quickSellPlate(plateId) {
    const plate = collectionCache.find(item => Number(item.id) === Number(plateId));
    if (!plate || !(await confirmQuickSell(plate))) return;
    try {
        await api(`/api/plates/${plateId}/quick-sell`, {
            method: "POST"
        });
        // Убираем проданный старый номер сразу, даже если барабаны ещё вращаются.
        // refresh() во время спина намеренно не заменяет весь список коллекции,
        // чтобы не показывать выпавший номер раньше завершения анимации.
        collectionCache = collectionCache.filter(item => Number(item.id) !== Number(plateId));
        renderCollection();
        await refresh({ afterSpin: true });
    } catch (e) {
        alert(e.message);
    }
}

function openCollectionPlateDetails(plateId) {
    const plate = collectionCache.find(item => Number(item.id) === Number(plateId));
    if (!plate) return;
    const overlay = document.createElement("div");
    overlay.className = "plate-details-overlay";
    overlay.innerHTML = `
        <section class="plate-details-modal" role="dialog" aria-modal="true" aria-labelledby="plate-details-title">
            <button type="button" class="plate-details-close" aria-label="Закрыть">×</button>
            <h3 id="plate-details-title">Информация о номере</h3>
            ${createMiniPlate(plate.number, plate.rarity)}
            <div class="plate-details-rarity">${escapeHtml(rarityNames[plate.rarity] || plate.rarity)}</div>
            <div class="plate-details-value">Оценка: <strong>${formatRubles(plate.market_value || 0)}</strong></div>
            <div class="plate-details-section-title">Особенности номера</div>
            ${Array.isArray(plate.tags) && plate.tags.length
                ? `<div class="plate-details-tags">${plate.tags.map(tag => `<span class="plate-details-tag">${escapeHtml(tag)}</span>`).join("")}</div>`
                : '<p class="plate-details-empty">Для этого номера пока нет дополнительных особенностей.</p>'}
            ${plate.is_listed ? '<div class="plate-details-status">Номер выставлен на продажу</div>' : ''}
        </section>`;
    const close = () => overlay.remove();
    overlay.addEventListener("click", event => {
        if (event.target === overlay || event.target.closest(".plate-details-close")) close();
    });
    document.addEventListener("keydown", function onEscape(event) {
        if (event.key === "Escape" && document.body.contains(overlay)) {
            close();
            document.removeEventListener("keydown", onEscape);
        }
    });
    document.body.appendChild(overlay);
    overlay.querySelector(".plate-details-close")?.focus();
}

function confirmCollectionSelectionMode() {
    return new Promise(resolve => {
        const overlay = document.createElement("div");
        overlay.className = "plate-details-overlay quick-sell-confirm-overlay";
        const finish = result => {
            overlay.remove();
            document.removeEventListener("keydown", onEscape);
            resolve(result);
        };
        const onEscape = event => { if (event.key === "Escape") finish(false); };
        overlay.innerHTML = `
            <section class="plate-details-modal quick-sell-confirm-modal" role="dialog" aria-modal="true" aria-labelledby="collection-select-title">
                <button type="button" class="plate-details-close" data-cancel aria-label="Закрыть">×</button>
                <div class="quick-sell-confirm-icon">☑️</div>
                <h3 id="collection-select-title">ВЫБОР НОМЕРОВ</h3>
                <p class="quick-sell-confirm-text">Отметь номера в коллекции, которые хочешь продать. Затем проверь количество и общую сумму перед подтверждением.</p>
                <div class="quick-sell-confirm-actions">
                    <button type="button" class="quick-sell-confirm-cancel" data-cancel>ОТМЕНА</button>
                    <button type="button" class="quick-sell-confirm-submit" data-confirm>ВЫБРАТЬ</button>
                </div>
            </section>`;
        overlay.addEventListener("click", event => {
            if (event.target === overlay || event.target.closest("[data-cancel]")) finish(false);
            if (event.target.closest("[data-confirm]")) finish(true);
        });
        document.addEventListener("keydown", onEscape);
        document.body.appendChild(overlay);
        overlay.querySelector("[data-confirm]")?.focus();
    });
}

$("collection-select-toggle")?.addEventListener("click", async () => {
    if (!collectionSelectMode && !(await confirmCollectionSelectionMode())) return;
    collectionSelectMode = !collectionSelectMode;
    if (!collectionSelectMode) selectedCollectionIds.clear();
    const button = $("collection-select-toggle");
    if (button) {
        button.setAttribute("aria-pressed", String(collectionSelectMode));
        button.textContent = "ВЫБРАТЬ";
        button.classList.toggle("is-open", collectionSelectMode);
    }
    renderCollection();
});

function confirmBulkQuickSell(plates, total) {
    return new Promise(resolve => {
        const overlay = document.createElement("div");
        overlay.className = "plate-details-overlay quick-sell-confirm-overlay";
        const finish = result => {
            overlay.remove();
            document.removeEventListener("keydown", onEscape);
            resolve(result);
        };
        const onEscape = event => { if (event.key === "Escape") finish(false); };
        const preview = plates.slice(0, 4).map(plate =>
            `<div class="quick-sell-bulk-plate">${createMiniPlate(plate.number, plate.rarity)}</div>`
        ).join("");
        const extra = plates.length > 4 ? `<p class="quick-sell-confirm-text">И ещё ${plates.length - 4} ном.</p>` : "";
        overlay.innerHTML = `
            <section class="plate-details-modal quick-sell-confirm-modal quick-sell-bulk-modal" role="dialog" aria-modal="true" aria-labelledby="quick-sell-bulk-title">
                <button type="button" class="plate-details-close" data-cancel aria-label="Закрыть">×</button>
                <div class="quick-sell-confirm-icon">💰</div>
                <h3 id="quick-sell-bulk-title">ПРОДАТЬ ВЫБРАННЫЕ?</h3>
                <p class="quick-sell-confirm-text">Выбрано номеров: <strong>${plates.length}</strong></p>
                <div class="quick-sell-bulk-preview">${preview}</div>
                ${extra}
                <p class="quick-sell-confirm-text">На баланс поступит:</p>
                <div class="quick-sell-confirm-price">${formatRubles(total)}</div>
                <div class="quick-sell-confirm-actions">
                    <button type="button" class="quick-sell-confirm-cancel" data-cancel>ОТМЕНА</button>
                    <button type="button" class="quick-sell-confirm-submit" data-confirm>ПРОДАТЬ</button>
                </div>
            </section>`;
        overlay.addEventListener("click", event => {
            if (event.target === overlay || event.target.closest("[data-cancel]")) finish(false);
            if (event.target.closest("[data-confirm]")) finish(true);
        });
        document.addEventListener("keydown", onEscape);
        document.body.appendChild(overlay);
        overlay.querySelector("[data-confirm]")?.focus();
    });
}

$("collection-bulk-sell")?.addEventListener("click", async () => {
    const button = $("collection-bulk-sell");
    const plates = collectionCache.filter(p => selectedCollectionIds.has(Number(p.id)) && !p.is_listed);
    if (!plates.length || button?.disabled) return;
    const total = plates.reduce((sum, p) => sum + Number(p.quick_sell_price || 0), 0);
    if (!(await confirmBulkQuickSell(plates, total))) return;

    if (button) button.disabled = true;
    let sold = 0;
    const failed = [];

    // Отправляем продажи одновременно, а не ждём ответа по каждому номеру
    // последовательно. Успешно проданные карточки убираются сразу по ответу API.
    await Promise.all(plates.map(async plate => {
        try {
            await api(`/api/plates/${plate.id}/quick-sell`, { method: "POST" });
            collectionCache = collectionCache.filter(p => Number(p.id) !== Number(plate.id));
            selectedCollectionIds.delete(Number(plate.id));
            sold++;
            renderCollection();
        } catch (error) {
            failed.push(`${plate.number}: ${error.message}`);
        }
    }));

    // После успешной массовой продажи выходим из режима выбора,
    // чтобы кнопка снова показывала «ВЫБРАТЬ», а не «ГОТОВО».
    if (sold > 0 && selectedCollectionIds.size === 0) {
        collectionSelectMode = false;
        const selectButton = $("collection-select-toggle");
        if (selectButton) {
            selectButton.setAttribute("aria-pressed", "false");
            selectButton.textContent = "ВЫБРАТЬ";
            selectButton.classList.remove("is-open");
        }
    }
    renderCollection();
    if (sold > 0) await refresh({ afterSpin: true });
    if (button) button.disabled = false;
    if (failed.length) alert(`Продано: ${sold}. Не удалось продать: ${failed.join("; ")}`);
});

function updateCollectionSelectionControls() {
    const button = $("collection-bulk-sell");
    if (!button) return;
    const count = selectedCollectionIds.size;
    button.hidden = !collectionSelectMode || count === 0;
    button.textContent = `ПРОДАТЬ (${count})`;
}

$("items").addEventListener("click", event => {
    if (collectionSelectMode && !event.target.closest("button, input, label")) {
        const card = event.target.closest(".collection-item.collection-selectable");
        if (card) {
            const id = Number(card.dataset.plateId || card.querySelector("[data-plate-details]")?.dataset.plateDetails);
            if (id) {
                try { tg?.HapticFeedback?.impactOccurred("light"); } catch (_) {}
                if (selectedCollectionIds.has(id)) selectedCollectionIds.delete(id);
                else selectedCollectionIds.add(id);
                renderCollection();
                return;
            }
        }
    }
    const detailsButton = event.target.closest("[data-plate-details]");
    const quickButton = event.target.closest("[data-quick-sell]");
    const listButton = event.target.closest("[data-list-plate]");
    const cancelListingButton = event.target.closest("[data-cancel-listing]");
    if (cancelListingButton) {
        marketAction("cancel", Number(cancelListingButton.dataset.cancelListing));
        return;
    }
    if (detailsButton) {
        openCollectionPlateDetails(Number(detailsButton.dataset.plateDetails));
        return;
    }
    if (quickButton) {
        quickSellPlate(Number(quickButton.dataset.quickSell));
        return;
    }
    if (listButton) listPlate(Number(listButton.dataset.listPlate));
});

// Кнопки рынка
$("market-items").addEventListener("click", event => {
    const buyButton = event.target.closest("[data-buy-listing]");
    const cancelButton = event.target.closest("[data-cancel-listing]");
    const bidButton = event.target.closest("[data-auction-bid]");
    const autoButton = event.target.closest("[data-auction-auto]");

    if (buyButton) marketAction("buy", Number(buyButton.dataset.buyListing));
    if (cancelButton && !cancelButton.disabled) marketAction("cancel", Number(cancelButton.dataset.cancelListing));
    if (bidButton) askAuctionBid(Number(bidButton.dataset.auctionBid), false);
    if (autoButton) askAuctionBid(Number(autoButton.dataset.auctionAuto), true);
});


function renderCollection() {
    const root = $("items");
    if (!root) return;
    const query = ($("collection-search")?.value || "").trim().toLowerCase();
    const rarity = $("collection-rarity")?.value || "all";
    const sort = $("collection-sort")?.value || "newest";

    let rows = collectionCache.filter(p => {
        const matchesSearch = !query ||
            String(p.number).toLowerCase().includes(query) ||
            String(rarityNames[p.rarity] || p.rarity).toLowerCase().includes(query) ||
            (p.tags || []).some(tag => String(tag).toLowerCase().includes(query));
        const matchesRarity = rarity === "all" || p.rarity === rarity || (rarity === "Legendary" && p.rarity === "Mythic");
        return matchesSearch && matchesRarity;
    });

    if (sort === "cheap") rows.sort((a,b) => Number(a.market_value || 0) - Number(b.market_value || 0));
    if (sort === "expensive") rows.sort((a,b) => Number(b.market_value || 0) - Number(a.market_value || 0));
    if (sort === "rarity") {
        const rank = {Common:0,Uncommon:1,Rare:2,Epic:3,Legendary:4,Mythic:4};
        rows.sort((a,b) => (rank[b.rarity] || 0) - (rank[a.rarity] || 0));
    }
    if (sort === "newest") rows.sort((a,b) => Number(b.id) - Number(a.id));

    const count = $("collection-count");
    if (count) count.textContent = collectionCache.length + " из " + collectionSlots + " номеров";

    for (const id of [...selectedCollectionIds]) {
        if (!collectionCache.some(p => Number(p.id) === id && !p.is_listed)) selectedCollectionIds.delete(id);
    }
    updateCollectionSelectionControls();
    root.innerHTML = rows.length
        ? rows.map(p => `
            <article class="item collection-item ${collectionSelectMode && !p.is_listed ? "collection-selectable" : ""} ${selectedCollectionIds.has(Number(p.id)) ? "is-selected" : ""}" data-plate-id="${p.id}">
                <div class="collection-plate-wrap">
                    ${createMiniPlate(p.number, p.rarity)}
                </div>
                <div class="collection-plate-meta">
                    ${collectionSelectMode ? '<span class="collection-details-button collection-details-muted">ВЫБРАТЬ НОМЕР</span>' : '<button type="button" class="collection-details-button" data-plate-details="' + p.id + '">ПОДРОБНЕЕ <span>↗</span></button>'}
                    <small class="collection-rarity-label">${escapeHtml(rarityNames[p.rarity] || p.rarity)}</small>
                </div>
                <small class="collection-value">Оценка: ${formatRubles(p.market_value || 0)}</small>
                ${p.is_listed
                    ? (p.listing_type === "auction"
                        ? (Number(p.listing_bid_count || 0) > 0
                            ? '<button type="button" class="collection-sale-status" disabled>🔨 АУКЦИОН · СНЯТИЕ НЕДОСТУПНО</button>'
                            : `<button type="button" class="collection-sale-status" data-cancel-listing="${p.listing_id}">🔨 СНЯТЬ С АУКЦИОНА</button>`)
                        : `<button type="button" class="collection-sale-status" data-cancel-listing="${p.listing_id}">НА РЫНКЕ · СНЯТЬ</button>`)
                    : `<div class="collection-actions">
                        <button class="market-action quick-sell" data-quick-sell="${p.id}">ПРОДАТЬ ЗА ${formatRubles(p.quick_sell_price || 0)}</button>
                        <button class="market-action" data-list-plate="${p.id}">ВЫСТАВИТЬ</button>
                      </div>`}
            </article>
        `).join("")
        : '<div class="empty">По этим фильтрам номеров нет.</div>';
}

function updateCollectionFilterIndicator() {
    const indicator = $("collection-filter-indicator");
    if (!indicator) return;
    const active = Boolean(($("collection-search")?.value || "").trim()) ||
        ($("collection-rarity")?.value || "all") !== "all" ||
        ($("collection-sort")?.value || "newest") !== "newest";
    indicator.hidden = !active;
}

$("collection-filter-toggle")?.addEventListener("click", () => {
    const button = $("collection-filter-toggle");
    const panel = $("collection-filter-panel");
    if (!button || !panel) return;
    const expanded = button.getAttribute("aria-expanded") === "true";
    button.setAttribute("aria-expanded", String(!expanded));
    panel.hidden = expanded;
    button.classList.toggle("is-open", !expanded);
});

["collection-search", "collection-rarity", "collection-sort"].forEach(id => {
    $(id)?.addEventListener("input", () => {
        renderCollection();
        updateCollectionFilterIndicator();
    });
    $(id)?.addEventListener("change", () => {
        renderCollection();
        updateCollectionFilterIndicator();
    });
});
updateCollectionFilterIndicator();

// =========================================================
// ОБНОВЛЕНИЕ ИГРЫ
// =========================================================

function renderProfile(me) {
    const root = $("profile-content");
    if (!root) return;
    const u = tg?.initDataUnsafe?.user || {};
    const name = u.first_name ? [u.first_name, u.last_name].filter(Boolean).join(" ") : me.username;
    const avatar = u.photo_url
        ? '<img class="profile-avatar" src="' + escapeHtml(u.photo_url) + '" alt="">'
        : '<div class="profile-avatar profile-avatar-placeholder">👤</div>';
    const date = me.created_at ? new Date(me.created_at * 1000).toLocaleDateString("ru-RU") : "—";
    const rarest = me.rarest_plate ? createMiniPlate(me.rarest_plate.number) + '<small>' + escapeHtml(rarityNames[me.rarest_plate.rarity] || me.rarest_plate.rarity) + '</small>' : '<small>Пока нет номеров</small>';
    const xp = Number(me.xp || 0);
    const level = Number(me.level || 1);
    window.currentPlayerLevel = level;
    const progress = Number(me.progress_percent || 0);
    const nextXp = Number(me.xp_to_next || 0);
    root.innerHTML = '<div class="profile-heading">' + avatar + '<div><strong>' + escapeHtml(name || "Игрок") + '</strong><small>ID: ' + escapeHtml(me.id) + '</small></div></div>' +
      '<section class="level-card">' +
      '<div class="level-card-top"><div><small>УРОВЕНЬ ИГРОКА</small><strong>Уровень ' + level + '</strong></div><button type="button" class="level-title level-title-button" data-open-levels aria-haspopup="dialog" aria-label="Посмотреть все звания">' + escapeHtml(me.title || "Новичок") + ' <span aria-hidden="true">⌄</span></button></div>' +
      '<div class="level-progress-track"><span style="width:' + progress + '%"></span></div>' +
      '<div class="level-progress-meta"><span>' + xp.toLocaleString("ru-RU") + ' XP</span><span>' + (nextXp ? nextXp.toLocaleString("ru-RU") + ' XP до уровня ' + (level + 1) : 'Максимальный уровень') + '</span></div>' +
      '<p class="level-howto">Опыт начисляется за прокрутки, редкие номера, сделки, задания и достижения.</p>' +
      '</section>' +
      '<div class="profile-stats">' +
      '<div><small>Баланс</small><b>' + formatRubles(me.coins) + '</b></div>' +
      '<div><small>Номеров сейчас</small><b>' + me.collection_count + '</b></div>' +
      '<div><small>Всего спинов</small><b>' + me.total_spins + '</b></div>' +
      '<div><small>Покупки</small><b>' + me.purchases_count + '</b></div>' +
      '<div><small>Продажи</small><b>' + me.sales_count + '</b></div>' +
      '<div><small>В игре с</small><b>' + date + '</b></div></div>' +
      '<div class="profile-rarest"><small>Самый редкий номер</small><div class="profile-rarest-plate">' + rarest + '</div></div>';
}
function showLevelInfo(currentLevel) {
    const levels = [
        { level: 1, title: "Новичок" },
        { level: 5, title: "Любитель номеров" },
        { level: 10, title: "Коллекционер" },
        { level: 15, title: "Знаток дорог" },
        { level: 20, title: "Эксперт" },
        { level: 30, title: "Мастер номеров" },
        { level: 40, title: "Ветеран" },
        { level: 50, title: "Легенда NUMBER RUSH" }
    ];
    document.querySelector(".levels-info-overlay")?.remove();
    const overlay = document.createElement("div");
    overlay.className = "plate-details-overlay levels-info-overlay";
    overlay.innerHTML = `
        <section class="plate-details-modal levels-info-modal" role="dialog" aria-modal="true" aria-labelledby="levels-info-title">
            <button type="button" class="plate-details-close" aria-label="Закрыть">×</button>
            <div class="levels-info-kicker">ПУТЬ ИГРОКА</div>
            <h3 id="levels-info-title">ЗВАНИЯ И УРОВНИ</h3>
            <p class="levels-info-note">Новое звание открывается при достижении указанного уровня.</p>
            <div class="levels-info-list">${levels.map(item => `
                <div class="levels-info-item ${currentLevel >= item.level ? "is-unlocked" : ""} ${currentLevel >= item.level && (!levels.find(next => next.level > item.level) || currentLevel < (levels.find(next => next.level > item.level)?.level || 101)) ? "is-current" : ""}">
                    <span class="levels-info-number">УР. ${item.level}</span>
                    <strong>${escapeHtml(item.title)}</strong>
                    <small>${currentLevel >= item.level ? "Открыто" : "Ещё закрыто"}</small>
                </div>`).join("")}</div>
        </section>`;
    const close = () => {
        overlay.remove();
        document.removeEventListener("keydown", onEscape);
    };
    const onEscape = event => { if (event.key === "Escape") close(); };
    overlay.addEventListener("click", event => {
        if (event.target === overlay || event.target.closest(".plate-details-close")) close();
    });
    document.addEventListener("keydown", onEscape);
    document.body.appendChild(overlay);
}
document.addEventListener("click", event => {
    const button = event.target.closest("[data-open-levels]");
    if (button) showLevelInfo(Number(window.currentPlayerLevel || 1));
});

let dailyStreakBonusReady = false;
let moreDailyNotificationCount = 0;
let moreAchievementReadyCount = 0;

function updateMoreNotificationIndicator() {
    const indicator = $("more-achievement-indicator");
    if (indicator) indicator.hidden = moreDailyNotificationCount + moreAchievementReadyCount === 0;
}

function renderDailyStreak(data) {
    const root = $("daily-streak");
    if (!root) return;
    const rewards = data.rewards || [1000, 1500, 2000, 2500, 3000, 3500, 5000];
    const nextDay = Number(data.next_day || 1);
    const claimed = Boolean(data.claimed_today);
    dailyStreakBonusReady = !claimed;
    root.innerHTML = `
        <div class="streak-card">
            <div class="streak-heading">
                <div>
                    <strong>🔥 Серия ежедневных входов</strong>
                    <p>Заходи каждый день и получай всё больше рублей. Пропуск дня обнулит серию.</p>
                </div>
                <span class="streak-count">${Number(data.streak || 0)} дн.</span>
            </div>
            <div class="streak-rewards">
                ${rewards.map((reward, index) => {
                    const isNext = !claimed && index + 1 === nextDay;
                    const isEarned = claimed && (index + 1 === Number(data.streak) % 7 || Number(data.streak) % 7 === 0 && index === 6);
                    return `
                        <div class="streak-day ${isEarned ? "is-earned" : ""} ${isNext ? "is-next is-claimable" : ""}"
                            ${isNext ? 'data-claim-streak="1" role="button" tabindex="0" aria-label="Забрать награду за день ' + (index + 1) + '"' : ""}>
                            <small>ДЕНЬ ${index + 1}</small>
                            <b>+${formatRubles(reward)}</b>
                        </div>
                    `;
                }).join("")}
            </div>
            <small class="streak-footnote">${claimed ? "Возвращайся завтра за следующей наградой." : "Нажми на выделенную награду, чтобы забрать её."}</small>
        </div>
    `;
}

async function claimDailyStreakReward(card) {
    if (!card || card.dataset.claiming === "true") return;
    card.dataset.claiming = "true";
    card.setAttribute("aria-busy", "true");
    triggerTapHaptic(card);
    try {
        await api("/api/daily-streak/claim", { method: "POST" });
        await refresh({ afterSpin: true });
        const streak = await api("/api/daily-streak");
        renderDailyStreak(streak);
    } catch (error) {
        alert(error.message);
        card.dataset.claiming = "false";
        card.removeAttribute("aria-busy");
    }
}

$("daily-streak")?.addEventListener("click", event => {
    const card = event.target.closest("[data-claim-streak]");
    if (card) claimDailyStreakReward(card);
});
$("daily-streak")?.addEventListener("keydown", event => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const card = event.target.closest("[data-claim-streak]");
    if (!card) return;
    event.preventDefault();
    claimDailyStreakReward(card);
});

function renderDailyTasks(data) {
    const root = $("daily-task-list");
    if (!root) return;
    const readyCount = (data.tasks || []).filter(task => task.completed && !task.claimed).length;
    const notificationCount = readyCount + (dailyStreakBonusReady ? 1 : 0);
    moreDailyNotificationCount = notificationCount;
    updateMoreNotificationIndicator();
    const badge = $("daily-task-badge");
    if (badge) {
        badge.textContent = notificationCount > 9 ? "9+" : String(notificationCount);
        badge.hidden = notificationCount === 0;
    }
    root.innerHTML = (data.tasks || []).map(task => {
        const progress = Math.min(Number(task.progress || 0), Number(task.target || 1));
        const percent = Math.round(progress / Math.max(1, Number(task.target)) * 100);
        return `
            <article class="daily-task-card ${task.completed ? "is-completed" : ""} ${task.claimed ? "is-claimed" : ""}">
                <div class="daily-task-top">
                    <div>
                        <strong>${escapeHtml(task.title)}</strong>
                        <p>${escapeHtml(task.description)}</p>
                    </div>
                    <span class="daily-task-reward">+${formatRubles(task.reward)}</span>
                </div>
                <div class="daily-task-progress"><span style="width:${percent}%"></span></div>
                <div class="daily-task-bottom">
                    <small>${progress} / ${task.target}</small>
                    <b>${task.claimed ? "НАГРАДА ПОЛУЧЕНА" : task.completed ? "ГОТОВО К ПОЛУЧЕНИЮ" : progress > 0 ? "В ПРОЦЕССЕ" : "НЕ НАЧАТО"}</b>
                </div>
                ${task.completed && !task.claimed ? `<button class="daily-task-claim" data-claim-task="${escapeHtml(task.key)}">ЗАБРАТЬ НАГРАДУ</button>` : ""}
            </article>
        `;
    }).join("");
}

function finishRewardClaim(button) {
    const card = button?.closest(".daily-task-card");
    if (card) {
        card.classList.add("is-claimed");
        const status = card.querySelector(".daily-task-bottom b");
        if (status) status.textContent = "НАГРАДА ПОЛУЧЕНА";
    }
    button?.remove();
}

async function claimDailyTask(taskKey, button) {
    if (!button || button.disabled) return;
    triggerTapHaptic(button);
    button.disabled = true;
    button.textContent = "ЗАБИРАЕМ…";
    try {
        await api(`/api/daily-tasks/${encodeURIComponent(taskKey)}/claim`, { method: "POST" });
        finishRewardClaim(button);
        refresh({ afterSpin: true }).catch(() => {});
    } catch (e) {
        alert(e.message);
        if (button.isConnected) {
            button.disabled = false;
            button.textContent = "ЗАБРАТЬ НАГРАДУ";
        }
    }
}

$("daily-task-list")?.addEventListener("click", event => {
    const button = event.target.closest("[data-claim-task]");
    if (button) claimDailyTask(button.dataset.claimTask, button);
});


let knownCompletedAchievementKeys = null;

function renderAchievements(data) {
    const root = $("achievement-list");
    if (!root) return;

    const achievements = data.achievements || [];
    const readyCount = achievements.filter(item => item.completed && !item.claimed).length;
    const completedKeys = new Set(achievements.filter(item => item.completed).map(item => String(item.key)));
    const newlyCompletedKey = knownCompletedAchievementKeys === null ? null : [...completedKeys].find(key => !knownCompletedAchievementKeys.has(key));
    knownCompletedAchievementKeys = completedKeys;
    const badge = $("achievement-badge");
    if (badge) {
        badge.textContent = readyCount > 9 ? "9+" : String(readyCount);
        badge.hidden = readyCount === 0;
    }
    moreAchievementReadyCount = readyCount;
    updateMoreNotificationIndicator();

    const orderedAchievements = [...achievements].sort((a, b) => Number(b.completed && !b.claimed) - Number(a.completed && !a.claimed) || Number(b.completed) - Number(a.completed));
    root.innerHTML = orderedAchievements.map(item => {
        const progress = Math.min(Number(item.progress || 0), Number(item.target || 1));
        const percent = Math.round(progress / Math.max(1, Number(item.target)) * 100);
        return `
            <article data-achievement-key="${escapeHtml(item.key)}" class="daily-task-card achievement-card ${item.completed ? "is-completed" : ""} ${item.claimed ? "is-claimed" : ""}">
                <div class="daily-task-top">
                    <div>
                        <strong>🏆 ${escapeHtml(item.title)}</strong>
                        <p>${escapeHtml(item.description)}</p>
                    </div>
                    <span class="daily-task-reward">+${formatRubles(item.reward)}</span>
                </div>
                <div class="daily-task-progress"><span style="width:${percent}%"></span></div>
                <div class="daily-task-bottom">
                    <small>${progress.toLocaleString("ru-RU")} / ${Number(item.target).toLocaleString("ru-RU")}</small>
                    <b>${item.claimed ? "НАГРАДА ПОЛУЧЕНА" : item.completed ? "ГОТОВО К ПОЛУЧЕНИЮ" : progress > 0 ? "В ПРОЦЕССЕ" : "НЕ НАЧАТО"}</b>
                </div>
                ${item.completed && !item.claimed ? `<button class="daily-task-claim" data-claim-achievement="${escapeHtml(item.key)}">ЗАБРАТЬ НАГРАДУ</button>` : ""}
            </article>
        `;
    }).join("");

    if (newlyCompletedKey !== null && !document.getElementById("achievements")?.classList.contains("hidden")) {
        requestAnimationFrame(() => {
            const card = [...root.querySelectorAll("[data-achievement-key]")].find(el => el.dataset.achievementKey === newlyCompletedKey);
            card?.scrollIntoView({ behavior: "smooth", block: "center" });
            if (card) {
                card.classList.add("achievement-just-unlocked");
                setTimeout(() => card.classList.remove("achievement-just-unlocked"), 2400);
            }
        });
    }
}

async function claimAchievement(key, button) {
    if (!button || button.disabled) return;
    triggerTapHaptic(button);
    button.disabled = true;
    button.textContent = "ЗАБИРАЕМ…";
    try {
        await api(`/api/achievements/${encodeURIComponent(key)}/claim`, { method: "POST" });
        finishRewardClaim(button);
        refresh({ afterSpin: true }).catch(() => {});
    } catch (e) {
        alert(e.message);
        if (button.isConnected) {
            button.disabled = false;
            button.textContent = "ЗАБРАТЬ НАГРАДУ";
        }
    }
}

$("achievement-list")?.addEventListener("click", event => {
    const button = event.target.closest("[data-claim-achievement]");
    if (button) claimAchievement(button.dataset.claimAchievement, button);
});


function renderShop(packages, regionOptions = [], pendingRegionCode = null, inventorySlots = 10) {
    regionPickerOptions = Array.isArray(regionOptions) ? regionOptions : [];
    regionPickerPendingCode = pendingRegionCode == null ? null : String(pendingRegionCode);
    const rublesRoot = $("shop-packages");
    const platesRoot = $("shop-plate-packages");
    if (!rublesRoot || !platesRoot) return;

    const rublePackages = (packages || []).filter(pack => pack.type !== "plate");
    const platePackages = (packages || []).filter(pack => pack.type === "plate");

    rublesRoot.innerHTML = rublePackages.map((pack, index) => `
        <article class="shop-package shop-ruble-card shop-ruble-card-${index + 1}">
            <div class="shop-ruble-card-head">
                <span class="shop-ruble-tier">${["СТАРТ", "ОПТИМАЛЬНЫЙ", "МАКСИМАЛЬНЫЙ"][index] || "ПАКЕТ"}</span>
                <span class="shop-ruble-icon" aria-hidden="true">₽</span>
            </div>
            <strong class="shop-ruble-amount">${formatRubles(pack.coins)}</strong>
            <span class="shop-ruble-caption">ИГРОВЫХ МОНЕТ</span>
            <button class="shop-buy-button" data-buy-package="${escapeHtml(pack.id)}"><span>⭐ ${Number(pack.stars)} Stars</span><span>КУПИТЬ</span></button>
        </article>
    `).join("");

    const inventoryRoot = $("shop-inventory-slots");
    if (inventoryRoot) {
        const full = Number(inventorySlots) >= 40;
        inventoryRoot.innerHTML = `
            <article class="shop-region-card inventory-slots-card ${full ? "is-pending" : ""}">
                <div class="shop-region-icon">📦</div>
                <div class="shop-region-copy">
                    <span class="shop-region-kicker">РАСШИРЕНИЕ ИНВЕНТАРЯ</span>
                    <strong>Место для номеров</strong>
                    <p>Сейчас: <b>${Number(inventorySlots)} / 40 слотов</b>. Покупка добавляет ещё 5 слотов.</p>
                </div>
                <div class="inventory-slots-progress"><span style="width:${Math.min(100, Number(inventorySlots) / 40 * 100)}%"></span></div>
                <div class="shop-region-price">${full ? "МАКСИМУМ ДОСТИГНУТ" : "+5 СЛОТОВ · 300 000₽"}</div>
                <button type="button" class="shop-buy-button shop-region-buy" data-buy-inventory-slots ${full ? "disabled" : ""}>${full ? "УЖЕ 40 ИЗ 40" : "КУПИТЬ ЗА 300 000₽"}</button>
            </article>`;
    }

    const regionRoot = $("shop-region-choice");
    if (regionRoot) {
        const activeRegion = regionPickerOptions.find(item => String(item.code) === String(regionPickerPendingCode));
        const regionLabel = activeRegion ? `РЕГИОН ${activeRegion.code} · ${activeRegion.name}` : "ВЫБРАТЬ РЕГИОН · 10 000₽";
        regionRoot.innerHTML = `
            <button type="button" class="shop-buy-button hero-region-open" data-open-region-picker>
                ${escapeHtml(regionLabel)}
            </button>`;
    }

    platesRoot.innerHTML = platePackages.map(pack => {
        const title = "ЛЕГЕНДАРНЫЙ";
        const plateLetters = "А777МР";
        const region = "77";
        return `
            <article class="shop-plate-card is-legendary">
                <div class="shop-plate-copy">
                    <span class="shop-rarity-label">◆ ЛЕГЕНДАРНАЯ СЕРИЯ</span>
                    <h4>${title} НОМЕР</h4>
                    <p>Гарантированная легендарная редкость. После оплаты нажми основную золотую кнопку «Легендарный спин» — номер появится только после прокрутки.</p>
                    <div class="shop-plate-price"><b>⭐ ${Number(pack.stars)} Stars</b> <span>ОПЛАТА TELEGRAM</span></div>
                    <button class="shop-buy-button" data-buy-package="${escapeHtml(pack.id)}">КУПИТЬ ЗА ${Number(pack.stars)} STARS</button>
                </div>
                <div class="shop-plate-visual" aria-label="Пример российского номерного знака">
                    <div class="shop-real-plate">${createMiniPlate(`${plateLetters} ${region}`)}</div>
                    <span class="shop-plate-caption">ПРИМЕР НОМЕРА</span>
                </div>
            </article>
        `;
    }).join("");
}

document.addEventListener("input", event => {
    if (event.target.id !== "shop-region-search") return;
    const search = event.target.value.trim().toLocaleLowerCase("ru");
    const select = $("shop-region-select");
    if (!select) return;
    const currentValue = select.value || regionPickerPendingCode || "";
    const filtered = regionPickerOptions.filter(item => {
        const label = `${item.code} ${item.name}`.toLocaleLowerCase("ru");
        return !search || label.includes(search);
    });
    select.innerHTML = filtered.map(item =>
        `<option value="${escapeHtml(item.code)}">${escapeHtml(item.code)} · ${escapeHtml(item.name)}</option>`
    ).join("");
    if (filtered.some(item => String(item.code) === String(currentValue))) select.value = String(currentValue);
    else if (filtered.length) select.selectedIndex = 0;
    const empty = $("shop-region-no-results");
    if (empty) empty.hidden = filtered.length > 0;
});

$("shop")?.addEventListener("click", event => {
    const tab = event.target.closest("[data-shop-view]");
    if (tab) {
        const view = tab.dataset.shopView;
        document.querySelectorAll("[data-shop-view]").forEach(button => {
            const active = button === tab;
            button.classList.toggle("active", active);
            button.setAttribute("aria-selected", String(active));
        });
        $("shop-rubles-view")?.classList.toggle("hidden", view !== "rubles");
        $("shop-plates-view")?.classList.toggle("hidden", view !== "plates");
        $("shop-cash-view")?.classList.toggle("hidden", view !== "cash");
        return;
    }
    const slotsButton = event.target.closest("[data-buy-inventory-slots]");
    if (slotsButton) {
        purchaseInventorySlots(slotsButton);
        return;
    }
    const buyButton = event.target.closest("[data-buy-package]");
    if (buyButton) buyStarPackage(buyButton.dataset.buyPackage, buyButton);
});


document.addEventListener("click", event => {
    if (event.target.closest("[data-close-region-result]") || event.target.classList.contains("region-result-overlay")) {
        $("shop-region-choice")?.querySelector(".region-result-overlay")?.remove();
        return;
    }
    const openButton = event.target.closest("[data-open-region-picker]");
    if (openButton) {
        if (regionPickerPendingCode) {
            deactivateRegionChoice(openButton);
            return;
        }
        const regionRoot = $("shop-region-choice");
        if (!regionRoot || regionRoot.querySelector(".region-picker-overlay")) return;
        const options = (regionPickerOptions || []).map(item =>
            `<option value="${escapeHtml(item.code)}" ${String(item.code) === String(regionPickerPendingCode || "") ? "selected" : ""}>${escapeHtml(item.code)} · ${escapeHtml(item.name)}</option>`
        ).join("");
        regionRoot.insertAdjacentHTML("beforeend", `
            <div class="region-picker-overlay">
                <div class="region-picker-modal" role="dialog" aria-modal="true" aria-label="Выбор региона">
                    <div class="region-picker-heading">ВЫБОР РЕГИОНА</div>
                    <input id="shop-region-search" class="region-picker-search" type="search" placeholder="Поиск региона или кода…" autocomplete="off">
                    <select id="shop-region-select" class="region-picker-select" size="7" aria-label="Список регионов">${options}</select>
                    <div id="shop-region-no-results" class="region-picker-empty" hidden>Ничего не найдено</div>
                    <div class="region-picker-actions">
                        <button type="button" class="region-picker-cancel" data-close-region-picker>ОТМЕНА</button>
                        <button type="button" class="shop-buy-button shop-region-buy" data-buy-region-choice>ВЫБРАТЬ</button>
                    </div>
                </div>
            </div>`);
        const confirmButton = regionRoot.querySelector("[data-buy-region-choice]");
        confirmButton?.addEventListener("click", () => purchaseRegionChoice(confirmButton));
        regionRoot.querySelector("#shop-region-search")?.focus();
        return;
    }
    if (event.target.closest("[data-close-region-picker]") || event.target.classList.contains("region-picker-overlay")) {
        $("shop-region-choice")?.querySelector(".region-picker-overlay")?.remove();
        return;
    }
});

async function purchaseInventorySlots(button) {
    if (button.disabled) return;
    button.disabled = true;
    button.textContent = "ПОКУПАЕМ…";
    try {
        const result = await api("/api/inventory-slots/purchase", { method: "POST" });
        currentCoins = Number(result.coins);
        collectionSlots = Number(result.inventory_slots);
        const coinsElement = $("coins");
        if (coinsElement) coinsElement.textContent = formatRubles(currentCoins);
        await refresh();
        alert(`Готово! Вместимость коллекции увеличена до ${collectionSlots} слотов.`);
    } catch (error) {
        alert(error.message);
        button.disabled = false;
        button.textContent = "КУПИТЬ ЗА 300 000₽";
    }
}

async function deactivateRegionChoice(button) {
    if (button.disabled) return;
    const root = $("shop-region-choice");
    if (!root || root.querySelector(".region-result-overlay")) return;
    root.insertAdjacentHTML("beforeend",
        '<div class="region-picker-overlay region-result-overlay"><div class="region-picker-modal region-result-modal" role="dialog" aria-modal="true" aria-label="Отключить регион"><h3 class="region-picker-heading">ОТКЛЮЧИТЬ РЕГИОН?</h3><p class="region-result-message">Следующие номера снова будут выпадать из разных регионов. Текущий выбранный регион перестанет действовать.</p><div class="region-confirm-actions"><button type="button" class="region-picker-cancel" data-close-region-result>ОСТАВИТЬ</button><button type="button" class="shop-buy-button region-result-ok" data-confirm-region-clear>ОТКЛЮЧИТЬ</button></div></div></div>');
    root.querySelector("[data-confirm-region-clear]")?.addEventListener("click", () => clearRegionChoice(button));
}

async function clearRegionChoice(button) {
    const root = $("shop-region-choice");
    const confirmButton = root?.querySelector("[data-confirm-region-clear]");
    if (button.disabled || confirmButton?.disabled) return;
    if (confirmButton) {
        confirmButton.disabled = true;
        confirmButton.textContent = "ОТКЛЮЧАЕМ…";
    }
    try {
        await api("/api/region-choice/clear", { method: "POST" });
        root?.querySelector(".region-result-overlay")?.remove();
        await refresh();
        if (root) root.insertAdjacentHTML("beforeend",
            '<div class="region-picker-overlay region-result-overlay"><div class="region-picker-modal region-result-modal" role="dialog" aria-modal="true"><div class="region-result-mark">✓</div><h3 class="region-picker-heading">РЕГИОН ОТКЛЮЧЁН</h3><p class="region-result-message">Закрепление снято. Следующие номера снова будут выпадать из разных регионов.</p><button type="button" class="shop-buy-button region-result-ok" data-close-region-result>ПОНЯТНО</button></div></div>');
    } catch (error) {
        root?.querySelector(".region-result-overlay")?.remove();
        if (root) root.insertAdjacentHTML("beforeend",
            '<div class="region-picker-overlay region-result-overlay"><div class="region-picker-modal region-result-modal" role="dialog" aria-modal="true"><h3 class="region-picker-heading">НЕ УДАЛОСЬ ОТКЛЮЧИТЬ РЕГИОН</h3><p class="region-result-message">' + escapeHtml(error.message) + '</p><button type="button" class="shop-buy-button region-result-ok" data-close-region-result>ПОНЯТНО</button></div></div>');
    }
}

async function purchaseRegionChoice(button) {
    const select = $("shop-region-select");
    const regionCode = select?.value;
    if (!regionCode || button.disabled) return;
    button.disabled = true;
    button.textContent = "ВЫБИРАЕМ…";
    try {
        const result = await api("/api/region-choice/purchase", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ region_code: regionCode })
        });
        currentCoins = Number(result.coins);
        const coinsElement = $("coins");
        if (coinsElement) coinsElement.textContent = formatRubles(currentCoins);
        $("shop-region-choice")?.querySelector(".region-picker-overlay")?.remove();
        updateSpinAvailability();
        await refresh();
        const root = $("shop-region-choice");
        if (root) root.insertAdjacentHTML("beforeend",
            '<div class="region-picker-overlay region-result-overlay"><div class="region-picker-modal region-result-modal" role="dialog" aria-modal="true"><div class="region-result-mark">✓</div><h3 class="region-picker-heading">РЕГИОН ВЫБРАН</h3><p class="region-result-message">Регион <b>' + escapeHtml(result.region_code) + '</b> закреплён. Каждый следующий спин будет с этим регионом.</p><button type="button" class="shop-buy-button region-result-ok" data-close-region-result>ПОНЯТНО</button></div></div>');
    } catch (error) {
        const root = $("shop-region-choice");
        if (root) root.insertAdjacentHTML("beforeend",
            '<div class="region-picker-overlay region-result-overlay"><div class="region-picker-modal region-result-modal" role="dialog" aria-modal="true"><h3 class="region-picker-heading">НЕ УДАЛОСЬ ВЫБРАТЬ РЕГИОН</h3><p class="region-result-message">' + escapeHtml(error.message) + '</p><button type="button" class="shop-buy-button region-result-ok" data-close-region-result>ПОНЯТНО</button></div></div>');
        button.disabled = false;
        button.textContent = "ВЫБРАТЬ";
    }
}
async function buyStarPackage(packageId, button) {
    if (!tg || typeof tg.openInvoice !== "function") {
        alert("Покупка Stars доступна только внутри Telegram.");
        return;
    }
    button.disabled = true;
    try {
        const invoice = await api(`/api/shop/${encodeURIComponent(packageId)}/invoice`, { method: "POST" });
        tg.openInvoice(invoice.invoice_url, async status => {
            if (status === "paid") {
                alert("Оплата принята! Покупка будет добавлена в игру после обработки платежа.");
                await refresh();
            } else if (status === "failed") {
                alert("Не удалось провести оплату. Попробуй ещё раз.");
            }
            button.disabled = false;
        });
    } catch (error) {
        alert(error.message);
        button.disabled = false;
    }
}

$("shop-packages")?.addEventListener("click", event => {
    const button = event.target.closest("[data-buy-package]");
    if (button) buyStarPackage(button.dataset.buyPackage, button);
});

function renderLeaderboard(data) {
    const root = $("leaderboard-content");
    if (!root) return;

    const playerAvatarMarkup = (url, name, extraClass = "") => url
        ? `<img class="leaderboard-avatar ${extraClass}" src="${escapeHtml(url)}" alt="" loading="lazy" referrerpolicy="no-referrer">`
        : `<span class="leaderboard-avatar leaderboard-avatar-placeholder ${extraClass}" aria-hidden="true">👤</span>`;

    const renderTable = (title, ranking, suffix, icon, displayValue = null) => {
        const mine = ranking?.my_rank;
        const rows = ranking?.top || [];
        const valueText = item => displayValue
            ? escapeHtml(displayValue(item))
            : `${Number(item.value).toLocaleString("ru-RU")} ${suffix}`;
        return `
            <section class="leaderboard-section">
                <h3>${icon} ${title}</h3>
                ${mine ? `<div class="leaderboard-me"><strong>ТВОЁ МЕСТО</strong><b>№${mine.rank}</b><small>${valueText(mine)}</small></div>` : ""}
                <div class="leaderboard-list">
                    ${rows.map(player => {
                        const place = `№${player.rank}`;
                        return `
                            <article class="leaderboard-player leaderboard-player-clickable ${player.is_me ? "is-me" : ""}" data-player-id="${escapeHtml(player.user_id || "")}" role="button" tabindex="0" aria-label="Статистика игрока ${escapeHtml(player.username || "Player")}">
                                <span class="leaderboard-place">${place}</span>
                                ${playerAvatarMarkup(player.avatar_url, player.username)}
                                <strong class="leaderboard-name">${escapeHtml(player.username || "Player")}${player.is_me ? " · Вы" : ""}</strong>
                                <b class="leaderboard-score">${valueText(player)}</b>
                            </article>
                        `;
                    }).join("") || '<p class="daily-tasks-note">Пока здесь никого нет.</p>'}
                </div>
            </section>
        `;
    };

    const best = data.best_plate;
    const bestRows = best?.top || [];
    const bestSection = `
        <section class="leaderboard-section leaderboard-best-plate">
            <h3>🏆 По лучшему номеру</h3>
            ${best?.my_rank ? `<div class="leaderboard-me"><strong>ТВОЁ МЕСТО · №${best.my_rank.rank}</strong><div class="leaderboard-best-plate-visual">${createMiniPlate(best.my_rank.number, best.my_rank.rarity || "Common")}</div><small>${escapeHtml(best.my_rank.rarity_ru || "")}</small></div>` : ""}
            <div class="leaderboard-list">
                ${bestRows.map(player => {
                    const place = `№${player.rank}`;
                    return `
                        <article class="leaderboard-player leaderboard-player-clickable ${player.is_me ? "is-me" : ""}" data-player-id="${escapeHtml(player.user_id || "")}" role="button" tabindex="0" aria-label="Статистика игрока ${escapeHtml(player.username || "Player")}">
                            <span class="leaderboard-place">${place}</span>
                            ${playerAvatarMarkup(player.avatar_url, player.username)}
                            <div class="leaderboard-best-player-info">
                                <strong class="leaderboard-name">${escapeHtml(player.username || "Player")}${player.is_me ? " · Вы" : ""}</strong>
                                <div class="leaderboard-best-plate-visual">${createMiniPlate(player.number, player.rarity || "Common")}</div>
                                <small class="leaderboard-best-rarity">${escapeHtml(player.rarity_ru || "")}</small>
                            </div>
                        </article>
                    `;
                }).join("") || '<p class="daily-tasks-note">Пока здесь никого нет.</p>'}
            </div>
        </section>`;
    // Порядок колонок: прокрутки слева, лучший номер по центру, деньги справа.
    root.innerHTML =
        renderTable("По прокруткам", data.spins, "спинов", "🎰") +
        renderTable("По опыту", data.xp, "", "⭐", player => player.title || "Новичок") +
        bestSection +
        renderTable("По балансу", data.money, "руб.", "💰");
}


async function showPublicPlayerStats(playerId) {
    if (!playerId) return;
    document.querySelector(".public-player-overlay")?.remove();
    const overlay = document.createElement("div");
    overlay.className = "plate-details-overlay public-player-overlay";
    overlay.innerHTML = '<section class="plate-details-modal public-player-modal" role="dialog" aria-modal="true"><button type="button" class="plate-details-close" aria-label="Закрыть">×</button><div class="public-player-loading">Загружаем статистику игрока…</div></section>';
    const close = () => {
        overlay.remove();
        document.removeEventListener("keydown", onEscape);
    };
    const onEscape = event => { if (event.key === "Escape") close(); };
    overlay.addEventListener("click", event => {
        if (event.target === overlay || event.target.closest(".plate-details-close")) close();
    });
    document.addEventListener("keydown", onEscape);
    document.body.appendChild(overlay);
    try {
        const p = await api("/api/player/" + encodeURIComponent(playerId));
        const rarityOrder = ["Legendary", "Epic", "Rare", "Uncommon", "Common"];
        const rarityLabels = {Legendary:"Легендарные",Epic:"Эпические",Rare:"Редкие",Uncommon:"Необычные",Common:"Обычные"};
        const rarityMarkup = rarityOrder.filter(key => Number(p.rarities?.[key] || 0) > 0)
            .map(key => '<div class="public-player-rarity"><span>' + rarityLabels[key] + '</span><b>' + Number(p.rarities[key]) + '</b></div>').join("");
        const bestMarkup = p.best_plate
            ? '<div class="public-player-best">' + createMiniPlate(p.best_plate.number, p.best_plate.rarity || "Common") + '<small>' + escapeHtml(p.best_plate.rarity_ru || "") + '</small></div>'
            : '<div class="public-player-empty">Пока нет номеров в коллекции</div>';
        overlay.querySelector(".public-player-modal").innerHTML = `
            <button type="button" class="plate-details-close" aria-label="Закрыть">×</button>
            <div class="public-player-heading">${p.avatar_url ? `<img class="public-player-avatar" src="${escapeHtml(p.avatar_url)}" alt="" referrerpolicy="no-referrer">` : '<div class="public-player-avatar public-player-avatar-placeholder">👤</div>'}<div><div class="public-player-kicker">ПРОФИЛЬ ИГРОКА</div><h3 class="public-player-name">${escapeHtml(p.username || "Player")}</h3></div></div>
            <div class="public-player-level"><strong>Уровень ${Number(p.level)}</strong><span>${escapeHtml(p.title || "Новичок")}</span><small>${Number(p.xp).toLocaleString("ru-RU")} XP · до следующего уровня: ${Number(p.xp_to_next).toLocaleString("ru-RU")} XP</small><div class="public-player-xp"><i style="width:${Math.max(0,Math.min(100,Number(p.progress_percent)||0))}%"></i></div></div>
            <div class="public-player-stats">
                <div><small>Баланс</small><b>${formatRubles(p.coins)}</b></div>
                <div><small>Всего спинов</small><b>${Number(p.total_spins).toLocaleString("ru-RU")}</b></div>
                <div><small>Коллекция</small><b>${Number(p.collection_count)} / ${Number(p.collection_limit || 10)}</b></div>
                <div><small>Редких номеров</small><b>${Number(p.rare_plates).toLocaleString("ru-RU")}</b></div>
                <div><small>Продаж</small><b>${Number(p.sales_count).toLocaleString("ru-RU")}</b></div>
                <div><small>Покупок</small><b>${Number(p.purchases_count).toLocaleString("ru-RU")}</b></div>
            </div>
            <h4>ЛУЧШИЙ НОМЕР</h4>${bestMarkup}
            <h4>СОСТАВ КОЛЛЕКЦИИ</h4><div class="public-player-rarities">${rarityMarkup || '<span class="public-player-empty">Коллекция пока пуста</span>'}</div>
            <div class="public-player-trades"><span>Продано на рынке: <b>${formatRubles(p.sales_total)}</b></span><span>Покупки на рынке: <b>${formatRubles(p.purchases_total)}</b></span></div>
        `;
    } catch (error) {
        const body = overlay.querySelector(".public-player-modal");
        if (body) body.innerHTML = '<button type="button" class="plate-details-close" aria-label="Закрыть">×</button><p class="public-player-loading">' + escapeHtml(error.message || "Не удалось загрузить статистику") + '</p>';
    }
}


$("leaderboard-content")?.addEventListener("click", event => {
    const player = event.target.closest(".leaderboard-player-clickable[data-player-id]");
    if (player) showPublicPlayerStats(player.dataset.playerId);
});
$("leaderboard-content")?.addEventListener("keydown", event => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const player = event.target.closest(".leaderboard-player-clickable[data-player-id]");
    if (player) { event.preventDefault(); showPublicPlayerStats(player.dataset.playerId); }
});

async function refresh({ afterSpin = false } = {}) {
    const me = await api("/api/me");
    renderProfile(me);

    freeSpinSeconds = Number(me.free_spin_seconds ?? 0);
    bonusSpinProgress = Number(me.bonus_spin_progress ?? 0);
    bonusSpinsPending = Number(me.bonus_spins_pending ?? 0);
    legendarySpinsPending = Number(me.legendary_spins_pending ?? 0);
    collectionSlots = Number(me.collection_limit ?? 10);
    currentCoins = Number(me.coins ?? 0);
    preferredRegionCode = me.preferred_region_code || null;
    renderRescueFund(me);
    updateSpinAvailability();

    if (freeSpinTimer) {
        clearInterval(freeSpinTimer);
    }

    updateFreeSpinTimer();
    freeSpinTimer = setInterval(updateFreeSpinTimer, 1000);

    const coinsElement = $("coins");
    const spinsElement = $("spins");

    if (coinsElement) {
        coinsElement.textContent = formatRubles(me.coins);
    }

    if (spinsElement) {
        spinsElement.textContent = me.spins;
    }

   
    // После спина обновляем только данные, которые реально изменились.
    // При полной загрузке все независимые запросы выполняются одновременно.
    const optionalRequests = afterSpin ? [] : [
        api("/api/market?limit=30"),
        api("/api/leaderboard"),
        api("/api/daily-streak"),
        api("/api/shop"),
        api("/api/region-choice/options")
    ];
    const [
        latestCollection, dailyTasks, achievements,
        latestMarket, leaderboard, dailyStreak, shopPackages, regionOptions
    ] = await Promise.all([
        api("/api/collection"),
        api("/api/daily-tasks"),
        api("/api/achievements"),
        ...optionalRequests
    ]);

    if (!spinInProgress) {
        collectionCache = latestCollection;
        renderCollection();
    }
    renderDailyTasks(dailyTasks);
    renderAchievements(achievements);

    if (!afterSpin) {
        // Cloudflare returns the paginated envelope; the Render reserve API
        // still returns a legacy array, which remains fully supported.
        const marketPage = Array.isArray(latestMarket)
            ? { items: latestMarket, next_cursor: null, has_more: false }
            : latestMarket;
        marketCache = marketPage.items || [];
        marketNextCursor = marketPage.next_cursor || null;
        marketHasMore = Boolean(marketPage.has_more);
        renderMarket();
        renderLeaderboard(leaderboard);
        renderDailyStreak(dailyStreak);
        renderShop(shopPackages, regionOptions, me.preferred_region_code || me.next_region_code || null, collectionSlots);
    }
}

// =========================================================
// КНОПКА СПИНА
// =========================================================

function showCollectionFullModal() {
    const overlay = document.createElement("div");
    overlay.className = "plate-details-overlay collection-full-overlay";
    overlay.innerHTML = `
        <section class="plate-details-modal collection-full-modal" role="dialog" aria-modal="true" aria-labelledby="collection-full-title">
            <button type="button" class="plate-details-close" aria-label="Закрыть">×</button>
            <div class="collection-full-icon">📦</div>
            <h3 id="collection-full-title">Коллекция заполнена</h3>
            <p>Коллекция заполнена (${collectionCache.length} из ${collectionSlots}). Освободи место или купи дополнительные слоты в магазине.</p>
            <button type="button" class="collection-full-action">Понятно</button>
        </section>`;
    const close = () => {
        overlay.remove();
        document.removeEventListener("keydown", onEscape);
    };
    const onEscape = event => {
        if (event.key === "Escape" && document.body.contains(overlay)) close();
    };
    overlay.addEventListener("click", event => {
        if (event.target === overlay || event.target.closest(".plate-details-close, .collection-full-action")) close();
    });
    document.addEventListener("keydown", onEscape);
    document.body.appendChild(overlay);
    overlay.querySelector(".collection-full-action")?.focus();
}

async function runSpin(spinType = "paid") {
    const useFree = spinType === "daily" || spinType === "bonus";
    if (spinInProgress) return;
    if (collectionCache.length >= collectionSlots) {
        showCollectionFullModal();
        return;
    }
    // Сразу убираем описание и редкость предыдущего номера на время новой прокрутки.
    document.querySelectorAll(".plate-details-overlay:not(.collection-full-overlay)").forEach(overlay => overlay.remove());
    const previousRarity = $("rarity");
    if (previousRarity) {
        previousRarity.textContent = "";
        previousRarity.style.color = "";
        previousRarity.classList.remove(
            "rarity-reveal-common", "rarity-reveal-uncommon", "rarity-reveal-rare",
            "rarity-reveal-epic", "rarity-reveal-legendary"
        );
    }
    const previousAnalysis = $("plate-analysis");
    if (previousAnalysis) previousAnalysis.innerHTML = "";
    spinInProgress = true;
    spinHaptic(useFree);
    const spinButton = $("spin");
    const freeButton = $("free-spin-button");
    updateSpinAvailability();
    updateFreeSpinTimer();
    if (spinButton) spinButton.disabled = true;
    if (freeButton) freeButton.disabled = true;
    if ($("hint")) $("hint").textContent = "🎰 Барабаны вращаются...";

    try {
        const spinUrl = spinType === "legendary" ? "/api/spin?legendary=true" : spinType === "daily" ? "/api/spin?free=true" : spinType === "bonus" ? "/api/spin?bonus=true" : "/api/spin";
        const result = await api(spinUrl, {
            method: "POST"
        });

        // Запрашиваем обновлённую коллекцию заранее, но не показываем номер
        // до полного завершения анимации прокрутки.
        const collectionSync = api("/api/collection").catch(() => null);

        const coinsElement = $("coins");
        const spinsElement = $("spins");
        currentCoins = Number(result.coins ?? currentCoins);
        updateSpinAvailability();
        if (coinsElement) coinsElement.textContent = formatRubles(result.coins);
        if (spinsElement) spinsElement.textContent = result.spins;

        legendarySpinsPending = Number(result.legendary_spins_pending ?? legendarySpinsPending);
        updateSpinAvailability();
        const spinMood = chooseSpinMood();
        await animatePlate(result.plate.number, result.plate.rarity, spinMood);
        const latestCollection = await collectionSync;
        if (latestCollection) {
            collectionCache = latestCollection;
            renderCollection();
        }

        const rarityText = rarityNames[result.plate.rarity] || result.plate.rarity.toUpperCase();
        const tags = result.plate.tags || [];
        const analysisRoot = $("plate-analysis");
        if (analysisRoot) analysisRoot.innerHTML = "";
        let message = rarityText;
        if (tags.length > 0) message += " • " + tags.join(" • ");
        $("rarity").textContent = message;
        if ($("hint")) $("hint").textContent = tags.length > 0 ? "✨ " + tags.join(" • ") : "Номер добавлен в коллекцию!";
    } catch (e) {
        if (String(e.message || "").toLowerCase().includes("коллекция заполнена")) {
            showCollectionFullModal();
        } else if ($("hint")) {
            $("hint").textContent = e.message;
        }
        await refresh().catch(() => {});
    } finally {
        spinInProgress = false;
        updateSpinAvailability();
        updateFreeSpinTimer();
        // Обновляем остальные разделы в фоне, не задерживая кнопку следующей прокрутки.
        refresh({ afterSpin: true }).catch(() => {});
    }
}

$("spin").addEventListener("click", () => runSpin(legendarySpinsPending > 0 ? "legendary" : false));
$("free-spin-button").addEventListener("click", () => {
    if (bonusSpinsPending > 0) runSpin("bonus");
    else if (freeSpinSeconds <= 0) runSpin("daily");
});


// =========================================================
// ПЕРЕКЛЮЧЕНИЕ ВКЛАДОК
// =========================================================

const moreToggle = $("more-toggle");
const moreNav = $("more-nav");

if (moreToggle && moreNav) {
    moreToggle.addEventListener("click", () => {
        const isOpen = moreNav.classList.toggle("hidden") === false;
        moreToggle.setAttribute("aria-expanded", String(isOpen));
        moreToggle.classList.toggle("active", isOpen);
    });
}

document.querySelectorAll(".tab").forEach(btn => {
    btn.addEventListener("click", () => {
        document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b === btn));
        if (btn.dataset.tab === "shop") {
            document.querySelectorAll("[data-shop-view]").forEach(tab => {
                const active = tab.dataset.shopView === "cash";
                tab.classList.toggle("active", active);
                tab.setAttribute("aria-selected", String(active));
            });
            $("shop-rubles-view")?.classList.add("hidden");
            $("shop-plates-view")?.classList.add("hidden");
            $("shop-cash-view")?.classList.remove("hidden");
        }
        ["collection", "market", "garage", "leaderboard", "daily-tasks", "achievements", "shop", "profile"].forEach(id => {
            const panel = $(id);
            if (panel) panel.classList.toggle("hidden", btn.dataset.tab !== id);
        });
        // При выборе раздела из меню «Ещё» оставляем подменю раскрытым.
        if (!btn.closest("#more-nav")) {
            if (moreNav) moreNav.classList.add("hidden");
            if (moreToggle) {
                moreToggle.setAttribute("aria-expanded", "false");
                moreToggle.classList.remove("active");
            }
        } else if (moreToggle) {
            moreToggle.setAttribute("aria-expanded", "true");
            moreToggle.classList.add("active");
        }
    });
});


// =========================================================
// ПЕРВАЯ ЗАГРУЗКА
// =========================================================

refresh().catch(e => {
    if ($("items")) {
        $("items").textContent = e.message;
    }

    if ($("hint")) {
        if ($("hint")) $("hint").textContent = e.message;
    }
});
