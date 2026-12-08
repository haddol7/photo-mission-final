"use strict";

function initMissionCalendar(root) {
    const calendar = root.querySelector(".schedule-calendar");
    const nativeFields = root.querySelector(".schedule-native");
    const kind = nativeFields.querySelector("select");
    const start = nativeFields.querySelector("input");
    const days = calendar.querySelector(".calendar-days");
    const monthLabel = calendar.querySelector("#calendar-month");
    const choice = calendar.querySelector(".calendar-choice");
    const monthButtons = [...calendar.querySelectorAll("[data-month]")];

    const iso = date => date.toISOString().slice(0, 10);
    const parseDate = value => new Date(value + "T00:00:00Z");
    function monthDay(date, monthOffset, day) {
        const result = new Date(0);
        result.setUTCFullYear(date.getUTCFullYear(), date.getUTCMonth() + monthOffset, day);
        return result;
    }
    const today = calendar.dataset.today;
    const longDate = new Intl.DateTimeFormat("ko-KR", {dateStyle: "full", timeZone: "UTC"});
    let focusDay = parseDate(start.value || today);
    let month = monthDay(focusDay, 0, 1);
    const modeButtons = [...kind.options].map(option => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "secondary";
        button.dataset.kind = option.value;
        button.textContent = option.value === "any" ? "제한 없음" : option.textContent;
        button.addEventListener("click", () => {
            kind.value = option.value;
            draw();
        });
        calendar.querySelector(".calendar-modes").append(button);
        return button;
    });

    function runsOn(day, selected) {
        if (kind.value === "any" || !selected || day < selected) return false;
        if (kind.value === "daily") return true;
        if (kind.value === "weekly") return day.getUTCDay() === selected.getUTCDay();
        if (kind.value === "monthly") return day.getUTCDate() === selected.getUTCDate();
        return day.getTime() === selected.getTime();
    }

    function draw(focus = false) {
        const selected = kind.value !== "any" && start.value ? parseDate(start.value) : null;
        const selectedKey = selected && iso(selected);
        monthLabel.textContent = month.getUTCFullYear() + "년 " + (month.getUTCMonth() + 1) + "월";
        monthButtons[0].disabled = month.getUTCFullYear() === 1 && month.getUTCMonth() === 0;
        monthButtons[1].disabled = month.getUTCFullYear() === 9999 && month.getUTCMonth() === 11;
        for (const button of modeButtons) button.setAttribute("aria-pressed", String(button.dataset.kind === kind.value));

        days.replaceChildren();
        for (let gap = 0; gap < month.getUTCDay(); gap++) days.append(document.createElement("span"));
        const last = monthDay(month, 1, 0).getUTCDate();
        for (let i = 1; i <= last; i++) {
            const date = monthDay(month, 0, i);
            const key = iso(date);
            const available = runsOn(date, selected);
            const button = document.createElement("button");
            button.type = "button";
            button.className = "calendar-day";
            button.textContent = i;
            button.dataset.date = key;
            button.tabIndex = key === iso(focusDay) ? 0 : -1;
            button.setAttribute("aria-pressed", String(key === selectedKey));
            button.setAttribute("aria-label", longDate.format(date) + (available ? " 인증 가능" : ""));
            if (key === today) button.setAttribute("aria-current", "date");
            if (available) button.classList.add("calendar-run");
            days.append(button);
            if (focus && button.tabIndex === 0) button.focus();
        }
        if (kind.value === "any") choice.textContent = "날짜 제한 없이 인증할 수 있어요.";
        else if (!selected) choice.textContent = "달력에서 날짜를 선택하세요.";
        else choice.textContent = longDate.format(selected) + (kind.value === "once" ? "에만 인증" : "부터 " + kind.selectedOptions[0].textContent + " 인증");
    }

    days.addEventListener("click", event => {
        const button = event.target.closest("button[data-date]");
        if (!button) return;
        if (kind.value === "any") kind.value = "once";
        start.value = button.dataset.date;
        focusDay = parseDate(start.value);
        draw(true);
    });
    days.addEventListener("keydown", event => {
        const button = event.target.closest("button[data-date]");
        const offsets = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7};
        const offset = offsets[event.key];
        if (!button || !offset) return;
        event.preventDefault();
        const date = parseDate(button.dataset.date);
        date.setUTCDate(date.getUTCDate() + offset);
        if (date.getUTCFullYear() < 1 || date.getUTCFullYear() > 9999) return;
        focusDay = date;
        month = monthDay(focusDay, 0, 1);
        draw(true);
    });
    for (const button of monthButtons) {
        button.addEventListener("click", () => {
            month = monthDay(month, Number(button.dataset.month), 1);
            focusDay = month;
            draw();
        });
    }

    draw();
    nativeFields.hidden = true;
    calendar.hidden = false;
}

if (document.querySelector(".schedule-calendar")) initMissionCalendar(document);
