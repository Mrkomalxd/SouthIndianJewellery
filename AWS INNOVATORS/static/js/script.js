/* ==========================================================================
   SVARNA HERITAGE — Shared Frontend API Client & UI Utilities
   ========================================================================== */

const Svarna = (() => {
  function esc(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function inr(num) {
    const n = Math.round(Number(num) || 0);
    const neg = n < 0;
    const s = Math.abs(n).toString();
    let formatted = s;
    if (s.length > 3) {
      const last3 = s.slice(-3);
      let rest = s.slice(0, -3);
      const parts = [];
      while (rest.length > 2) {
        parts.unshift(rest.slice(-2));
        rest = rest.slice(0, -2);
      }
      if (rest) parts.unshift(rest);
      formatted = parts.join(",") + "," + last3;
    }
    return `${neg ? "-" : ""}₹${formatted}`;
  }

  function formatDate(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString("en-IN", {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return iso;
    }
  }

  function toast(message, type = "info", duration = 3400) {
    let wrap = document.getElementById("toast-container");
    if (!wrap) {
      wrap = document.createElement("div");
      wrap.id = "toast-container";
      wrap.className = "toast-container";
      document.body.appendChild(wrap);
    }
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.innerHTML = `<span>${esc(message)}</span><button type="button" aria-label="Close" style="background:none;border:none;color:inherit;cursor:pointer;font-size:18px;line-height:1;">&times;</button>`;
    el.querySelector("button").onclick = () => el.remove();
    wrap.appendChild(el);
    setTimeout(() => {
      if (el.isConnected) el.remove();
    }, duration);
  }

  async function api(path, options = {}) {
    const config = {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      credentials: "same-origin",
      ...options,
    };
    const res = await fetch(path, config);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function updateBadges(wishCount, cartCount) {
    const wEl = document.getElementById("nav-wish-count");
    const cEl = document.getElementById("nav-cart-count");
    if (wEl && typeof wishCount === "number") {
      wEl.textContent = wishCount;
      wEl.classList.toggle("hidden", wishCount <= 0);
    }
    if (cEl && typeof cartCount === "number") {
      cEl.textContent = cartCount;
      cEl.classList.toggle("hidden", cartCount <= 0);
    }
  }

  async function toggleWishlist(itemId, btn) {
    const isActive = btn.classList.contains("active");
    try {
      if (isActive) {
        const res = await api(`/api/wishlist/${encodeURIComponent(itemId)}`, { method: "DELETE" });
        btn.classList.remove("active");
        btn.setAttribute("aria-label", "Add to wishlist");
        if (btn.dataset.labelActive) btn.textContent = btn.dataset.labelInactive || "Save to Wishlist";
        updateBadges(res.wish_count, undefined);
        toast("Removed from wishlist.", "info");
      } else {
        const res = await api("/api/wishlist", {
          method: "POST",
          body: JSON.stringify({ item_id: itemId }),
        });
        btn.classList.add("active");
        btn.setAttribute("aria-label", "Remove from wishlist");
        if (btn.dataset.labelActive) btn.textContent = btn.dataset.labelActive;
        updateBadges(res.wish_count, undefined);
        toast("Saved to your bridal wishlist.", "success");
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function addToCart(itemId, quantity = 1, btn = null) {
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/cart", {
        method: "POST",
        body: JSON.stringify({ item_id: itemId, quantity }),
      });
      updateBadges(undefined, res.item_count);
      toast(res.message || "Added to shopping bag.", "success");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function renderProductCard(item) {
    const lowStock = item.stock > 0 && item.stock <= 2;
    const badgeLabel = item.stock <= 0 ? "Sold Out" : lowStock ? `Only ${item.stock} Left` : item.badge || item.tradition;
    const wishActive = item.is_wished ? "active" : "";
    return `
      <article class="product-card">
        <div class="product-media">
          <a href="/jewelry/${encodeURIComponent(item.item_id)}">
            <img src="${esc(item.image_url)}" alt="${esc(item.name)}" loading="lazy">
          </a>
          <span class="product-badge ${lowStock || item.stock <= 0 ? "low" : ""}">${esc(badgeLabel)}</span>
          <button type="button" class="wish-toggle ${wishActive}" aria-label="${item.is_wished ? "Remove from wishlist" : "Add to wishlist"}" onclick="Svarna.toggleWishlist('${esc(item.item_id)}', this)">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="${item.is_wished ? "currentColor" : "none"}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>
          </button>
        </div>
        <div class="product-body">
          <div class="product-meta">
            <span>${esc(item.tradition)}</span>
            <span>${esc(item.category)}</span>
          </div>
          <a class="product-title" href="/jewelry/${encodeURIComponent(item.item_id)}">${esc(item.name)}</a>
          <div class="product-specs-mini">${esc(item.purity)} · ${esc(item.weight_grams)} g · ${esc(item.occasion)}</div>
          <div class="product-footer">
            <div class="product-price">${inr(item.price_inr)}<small>Incl. hallmarked purity</small></div>
            <button type="button" class="btn btn-primary btn-sm" ${item.stock <= 0 ? "disabled" : ""} onclick="Svarna.addToCart('${esc(item.item_id)}', 1, this)">
              ${item.stock <= 0 ? "Sold Out" : "Add to Bag"}
            </button>
          </div>
        </div>
      </article>
    `;
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => toast(`Copied '${text}' to clipboard.`, "success"));
    } else {
      toast(`Code: ${text}`, "info");
    }
  }

  // Mobile nav drawer
  document.addEventListener("DOMContentLoaded", () => {
    const toggle = document.getElementById("mobile-nav-toggle");
    const nav = document.getElementById("main-nav");
    if (toggle && nav) {
      toggle.addEventListener("click", () => nav.classList.toggle("open"));
    }
  });

  return { esc, inr, formatDate, toast, api, updateBadges, toggleWishlist, addToCart, renderProductCard, copyText };
})();
