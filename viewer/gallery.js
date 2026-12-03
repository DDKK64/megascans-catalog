function createGallery({
  savedSettings,
  resumeListingId = "",
  persistSettings,
  persistPosition,
  emptyDescription = "Run discovery to add listings."
} = {}) {
  const element = id => document.getElementById(id);
  const fields = [...document.querySelectorAll('input[name="fields"]')];
  const cards = element("cards");
  const categorySelect = element("category");
  const categoryFields = element("category-fields");
  const categoryChildren = new Map();
  const uncategorized = "uncategorized";
  const pageSizes = [12, 24, 48, 96];
  const sortModes = [...element("sort").options].map(option => option.value);
  const defaultSettings = {
    query: "", category: "", sort: element("sort").value, perPage: 24,
    size: 240, thumbnails: true, fields: ["title", "category"]
  };
  const number = new Intl.NumberFormat();
  const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

  let settings = restoreSettings(savedSettings);
  let catalog = [];
  let matches = [];
  let anchorId = resumeListingId;
  let page = 1;
  let pageCount = 0;
  let paginationKey = "";
  let cardsKey = "";
  let lastScrollY = 0;
  let scrollFrame;


  history.scrollRestoration = "manual";

  function settingNumber(value, fallback, min, max) {
    return Number.isInteger(value) && value >= min && value <= max ? value : fallback;
  }

  function categoryPath(value) {
    const parts = value.split("/").map(part => part.trim()).filter(Boolean);
    return parts.length ? `/${parts.join("/")}` : "";
  }

  function restoreSettings(saved = {}) {
    const category = typeof saved.category === "string" ? saved.category : "";
    return {
      query: typeof saved.query === "string" ? saved.query : "",
      category: category === uncategorized ? uncategorized : categoryPath(category),
      sort: sortModes.includes(saved.sort) ? saved.sort : defaultSettings.sort,
      perPage: pageSizes.includes(saved.perPage) ? saved.perPage : defaultSettings.perPage,
      size: settingNumber(saved.size, defaultSettings.size, 160, 420),
      thumbnails: typeof saved.thumbnails === "boolean" ? saved.thumbnails : defaultSettings.thumbnails,
      fields: Array.isArray(saved.fields)
        ? fields.map(field => field.value).filter(key => saved.fields.includes(key))
        : defaultSettings.fields
    };
  }

  function setNotice(message) {
    const notice = element("notice");
    notice.textContent = message;
    notice.hidden = !message;
  }

  function saveSettings() {
    persistSettings?.(settings).catch(() => {
      setNotice("The browser couldn’t save your display and filter settings.");
    });
  }

  function remember(id) {
    if (!id || id === anchorId) return;
    anchorId = id;
    persistPosition?.(id).catch(() => {
      setNotice("The browser couldn’t save your browsing position.");
    });
  }

  function layout() {
    const style = document.documentElement.style;
    style.setProperty("--thumbnail-target", `${settings.size}px`);
    element("size-value").value = `${settings.size} px`;
  }

  function synchronizeInputs() {
    for (const [id, value] of Object.entries({
      search: settings.query,
      sort: settings.sort,
      "page-size": settings.perPage,
      size: settings.size
    })) element(id).value = value;

    element("load-thumbnails").checked = settings.thumbnails;
    for (const field of fields) field.checked = settings.fields.includes(field.value);
    layout();
  }

  function searchText(listing) {
    return [listing.title, listing.category, ...listing.tags, listing.id].join(" ").toLocaleLowerCase();
  }

  function parseSearch(query) {
    const tags = [];
    const text = query.toLocaleLowerCase().replace(
      /(^|\s)tag:(?:"((?:[^"\\]|\\.)*)"?|([^\s"]*))/g,
      (_, boundary, quoted, word) => {
        const tag = (quoted?.replace(/\\(["\\])/g, "$1") ?? word).trim().replace(/\s+/g, " ");
        if (tag) tags.push(tag);
        return boundary;
      }
    );
    return { terms: text.trim().split(/\s+/).filter(Boolean), tags };
  }

  function categoryOptions(parent) {
    return [...categoryChildren.get(parent)].sort(collator.compare)
      .map(part => new Option(part, `${parent}/${part}`));
  }

  function updateSubcategories(select) {
    const field = select.parentElement;
    while (field.nextElementSibling) field.nextElementSibling.remove();
    if (select.selectedIndex === 0) return;

    let parent = select.value;
    while (parent && categoryChildren.get(parent)?.size) {
      const subcategory = createElement("select");
      subcategory.setAttribute("aria-label", `Subcategory of ${parent.slice(1).replaceAll("/", " / ")}`);
      subcategory.append(new Option("All subcategories", parent), ...categoryOptions(parent));
      const next = settings.category.startsWith(`${parent}/`)
        ? settings.category.slice(parent.length + 1).split("/", 1)[0]
        : "";
      subcategory.value = next ? `${parent}/${next}` : parent;

      const subcategoryField = createElement("div", "select-field");
      subcategoryField.append(subcategory);
      categoryFields.append(subcategoryField);
      if (!next) break;
      parent = subcategory.value;
    }
  }

  function updateCategories() {
    categoryChildren.clear();
    categoryChildren.set("", new Set());
    const paths = new Set(catalog.map(listing => listing.categoryPath));
    for (const path of paths) {
      if (!path) continue;
      let parent = "";
      for (const part of path.slice(1).split("/")) {
        categoryChildren.get(parent).add(part);
        parent += `/${part}`;
        if (!categoryChildren.has(parent)) categoryChildren.set(parent, new Set());
      }
    }

    const options = categoryOptions("");
    if (paths.has("")) options.push(new Option("Uncategorized", uncategorized));
    if (settings.category === uncategorized ? !paths.has("") : !categoryChildren.has(settings.category)) {
      settings.category = "";
    }
    categorySelect.replaceChildren(new Option("All categories", ""), ...options);
    categorySelect.value = settings.category.split("/", 2).join("/");
    updateSubcategories(categorySelect);
  }

  function filterCatalog() {
    const { terms, tags } = parseSearch(settings.query);
    const category = settings.category;
    matches = catalog.filter(listing => {
      if (category === uncategorized && listing.categoryPath) return false;
      if (category && category !== uncategorized && listing.categoryPath !== category &&
          !listing.categoryPath.startsWith(`${category}/`)) return false;
      return terms.every(term => listing.searchText.includes(term)) &&
        tags.every(tag => listing.searchTags.includes(tag));
    });
    if (settings.sort === "title") matches.sort((a, b) => collator.compare(a.title, b.title));
    if (settings.sort === "recent") matches.reverse();
    pageCount = Math.ceil(matches.length / settings.perPage);
  }

  function createElement(tag, className, value) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value) node.textContent = value;
    return node;
  }

  function appendThumbnail(media, fallback, src) {
    const image = createElement("img");
    image.alt = "";
    image.loading = "lazy";
    image.decoding = "async";
    image.referrerPolicy = "no-referrer";
    image.addEventListener("error", () => {
      image.remove();
      fallback.textContent = "Thumbnail unavailable";
      fallback.hidden = false;
    }, { once: true });
    fallback.hidden = true;
    image.src = src;
    media.append(image);
  }

  function createThumbnail(listing) {
    const media = createElement("div", "media");
    const fallback = createElement("span", "", "No thumbnail");
    fallback.setAttribute("aria-hidden", "true");
    media.append(fallback);
    if (listing.thumbnail) appendThumbnail(media, fallback, listing.thumbnail);
    return media;
  }

  function createCard(listing) {
    const link = createElement("a", "card");
    link.href = listing.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.dataset.id = listing.id;
    link.setAttribute("aria-label", `Open ${listing.title} on Fab`);
    if (settings.thumbnails) link.append(createThumbnail(listing));

    const copy = createElement("div", "card-copy");
    if (settings.fields.includes("title")) {
      copy.append(createElement("h3", "card-title", listing.title));
    }
    if (settings.fields.includes("category") && listing.category) {
      copy.append(createElement("p", "card-category", listing.category));
    }
    if (settings.fields.includes("tags") && listing.tags.length) {
      const tags = createElement("ul", "tags");
      tags.setAttribute("aria-label", "Tags");
      for (const tag of listing.tags) tags.append(createElement("li", "", tag));
      copy.append(tags);
    }
    if (settings.fields.includes("id")) {
      copy.append(createElement("p", "card-id", listing.id));
    }
    if (!settings.thumbnails && !copy.childElementCount) {
      copy.append(createElement("h3", "card-title", listing.title));
    }
    if (copy.childElementCount) link.append(copy);

    link.addEventListener("click", () => markCard(link));
    link.addEventListener("auxclick", event => {
      if (event.button === 1) markCard(link);
    });
    return link;
  }

  function markCard(card) {
    cards.querySelector("[data-resumed]")?.removeAttribute("data-resumed");
    card.dataset.resumed = "";
    remember(card.dataset.id);
  }

  function pageButton(target, label, glyph) {
    const button = createElement("button", "", glyph ?? String(target));
    button.type = "button";
    button.setAttribute("aria-label", label);
    button.disabled = target < 1 || target > pageCount;
    if (!glyph && target === page) button.setAttribute("aria-current", "page");
    button.addEventListener("click", () => goToPage(target));
    return button;
  }

  function pagination(nav) {
    const included = new Set([1, pageCount, page - 1, page, page + 1]);
    if (page <= 2) included.add(3);
    if (page >= pageCount - 1) included.add(pageCount - 2);
    const visible = [...included].filter(value => value >= 1 && value <= pageCount).sort((a, b) => a - b);
    const buttons = [pageButton(page - 1, "Previous page", "‹")];
    let previous = 0;
    for (const value of visible) {
      if (value - previous > 1) {
        const gap = createElement("span", "", "…");
        gap.setAttribute("aria-hidden", "true");
        buttons.push(gap);
      }
      buttons.push(pageButton(value, `Page ${value}`));
      previous = value;
    }
    buttons.push(pageButton(page + 1, "Next page", "›"));
    nav.replaceChildren(...buttons);
  }

  function render() {
    const start = (page - 1) * settings.perPage;
    const visible = matches.slice(start, start + settings.perPage);
    const key = JSON.stringify([visible, settings.thumbnails, settings.fields]);
    if (key !== cardsKey) {
      cards.replaceChildren(...visible.map(createCard));
      cardsKey = key;
    }

    const results = element("results-count");
    const total = number.format(catalog.length);
    const message = visible.length
      ? `${number.format(start + 1)}–${number.format(start + visible.length)} of ${number.format(matches.length)}` +
        (matches.length === catalog.length ? "" : ` matches · ${total} saved`)
      : catalog.length ? `0 matches · ${total} saved` : "0 saved";
    if (results.textContent !== message) results.textContent = message;

    element("empty").hidden = matches.length > 0;
    element("empty-title").textContent = catalog.length ? "No matching listings" : "Your catalog is empty";
    element("empty-description").textContent = catalog.length
      ? "Try a different search or category."
      : emptyDescription;
    const browse = element("empty-browse");
    if (browse) browse.hidden = catalog.length > 0;
    element("clear-filters").hidden = !catalog.length;

    const paginated = pageCount > 1;
    element("page-controls").hidden = !paginated;
    element("pages-bottom").hidden = !paginated;
    const nextPaginationKey = `${page}:${pageCount}`;
    if (paginated && nextPaginationKey !== paginationKey) {
      pagination(element("pages-top"));
      pagination(element("pages-bottom"));
      const jump = element("jump-to");
      jump.placeholder = String(page);
      jump.max = String(pageCount);
      jump.value = "";
    }
    paginationKey = nextPaginationKey;
  }

  function scrollToAnchor() {
    const card = [...cards.children].find(item => item.dataset.id === anchorId);
    if (card) {
      markCard(card);
      card.scrollIntoView({ block: "nearest", behavior: "instant" });
    }
    lastScrollY = window.scrollY;
  }

  function renderAtAnchor({ restore = false, reset = false } = {}) {
    filterCatalog();
    const index = reset ? -1 : matches.findIndex(listing => listing.id === anchorId);
    page = index >= 0 ? Math.floor(index / settings.perPage) + 1 : 1;
    if (index < 0) remember(matches[0]?.id);
    render();
    if (restore && index >= 0) scrollToAnchor();
    else lastScrollY = window.scrollY;
  }

  function goToPage(target) {
    if (!Number.isInteger(target) || target < 1 || target > pageCount || target === page) return;
    page = target;
    remember(matches[(page - 1) * settings.perPage]?.id);
    render();
    element("results-title").focus({ preventScroll: true });
    window.scrollTo({ top: 0, behavior: "instant" });
    lastScrollY = window.scrollY;
  }

  function trackScroll() {
    if (scrollFrame !== undefined) return;
    scrollFrame = requestAnimationFrame(() => {
      scrollFrame = undefined;
      if (window.scrollY === lastScrollY) return;
      lastScrollY = window.scrollY;
      const readingLine = Math.min(150, window.innerHeight * .25);
      for (const card of cards.children) {
        const bounds = card.getBoundingClientRect();
        if (bounds.bottom > readingLine && bounds.top < window.innerHeight) {
          cards.querySelector("[data-resumed]")?.removeAttribute("data-resumed");
          remember(card.dataset.id);
          break;
        }
      }
    });
  }

  function replaceCatalog(records, { restore = false } = {}) {
    catalog = records.map(listing => ({
      ...listing,
      categoryPath: categoryPath(listing.category ?? ""),
      searchText: searchText(listing),
      searchTags: listing.tags.map(tag => tag.toLocaleLowerCase())
    }));
    updateCategories();
    renderAtAnchor({ restore });
  }

  function reportReadError() {
    element("results-count").textContent = "Catalog unavailable";
    setNotice("The browser couldn’t open the local catalog.");
  }

  element("search").addEventListener("input", ({ target }) => {
    settings.query = target.value;
    saveSettings();
    renderAtAnchor({ reset: true });
  });
  categoryFields.addEventListener("change", ({ target }) => {
    settings.category = target.value;
    updateSubcategories(target);
    saveSettings();
    renderAtAnchor({ reset: true });
  });
  element("clear-filters").addEventListener("click", () => {
    settings.query = settings.category = "";
    element("search").value = categorySelect.value = "";
    updateSubcategories(categorySelect);
    saveSettings();
    renderAtAnchor({ reset: true });
    element("search").focus();
  });
  element("sort").addEventListener("change", ({ target }) => {
    settings.sort = target.value;
    saveSettings();
    renderAtAnchor({ restore: true });
  });
  element("page-size").addEventListener("change", ({ target }) => {
    settings.perPage = Number(target.value);
    saveSettings();
    renderAtAnchor({ restore: true });
  });
  element("jump").addEventListener("submit", event => {
    event.preventDefault();
    goToPage(element("jump-to").valueAsNumber);
  });

  element("load-thumbnails").addEventListener("change", ({ target }) => {
    settings.thumbnails = target.checked;
    saveSettings();
    renderAtAnchor({ restore: true });
  });
  element("size").addEventListener("input", ({ target }) => {
    settings.size = target.valueAsNumber;
    layout();
  });
  element("size").addEventListener("change", saveSettings);
  for (const field of fields) {
    field.addEventListener("change", () => {
      settings.fields = fields.filter(item => item.checked).map(item => item.value);
      saveSettings();
      render();
    });
  }
  window.addEventListener("scroll", trackScroll, { passive: true });

  const menus = [...document.querySelectorAll(".header-actions .menu")];
  for (const menu of menus) {
    menu.addEventListener("toggle", () => {
      if (menu.open) for (const other of menus) if (other !== menu) other.open = false;
    });
  }
  document.addEventListener("click", event => {
    for (const menu of menus) if (!menu.contains(event.target)) menu.open = false;
  });
  document.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    for (const menu of menus) {
      if (!menu.open) continue;
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });

  synchronizeInputs();

  return { replaceCatalog, reportReadError };
}

const storageKey = "megascans:" + location.pathname;
function readPreference(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(storageKey + key)) ?? fallback;
  } catch {
    return fallback;
  }
}
const gallery = createGallery({
  savedSettings: readPreference(":settings", {}),
  resumeListingId: readPreference(":position", ""),
  persistSettings: async value => localStorage.setItem(storageKey + ":settings", JSON.stringify(value)),
  persistPosition: async value => localStorage.setItem(storageKey + ":position", JSON.stringify(value))
});
try {
  gallery.replaceCatalog(JSON.parse(document.getElementById("catalog-data").textContent), { restore: true });
} catch {
  gallery.reportReadError();
}
