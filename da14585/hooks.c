/* Power-saving hooks for the stock LYWSD02 (DA14585) firmware 1.1.2_0097. All addresses are those of its first build, patch.py
 * translates them for the second one.
 * Linked by patch.py into space that only held debug texts; runs from retained RAM.
 *
 * Without a phone connected the chip has one job per minute: measure, transmit the new values,
 * update the display. In between only the Bluetooth transmissions wake it. While a phone is
 * connected everything runs at the stock one-second pace. */
#include <stdint.h>

/* Optional night mode, off by default: patch.py --night 5 updates the display only every
 * 5 minutes between these hours. */
#define NIGHT_START_HOUR 1
#define NIGHT_END_HOUR   6
#ifndef NIGHT_STEP_MIN
#define NIGHT_STEP_MIN   0
#endif

/* Bluetooth transmissions, in 0.625 ms. Somebody who wants to connect has to hear at least two of them,
 * which can take minutes at 10 s and with bad reception. Therefore every 2 s in the first minute of each
 * half hour, for 10 minutes after power-up and for 10 minutes after a connection. */
#ifndef ADV_SLOTS
#define ADV_SLOTS        16000
#endif
#define ADV_FAST         (ADV_SLOTS < 3200 ? ADV_SLOTS : 3200)
/* Optional, off by default: patch.py --rare-connect accepts connections only at these times. */
#ifndef RARE_CONNECT
#define RARE_CONNECT     0
#endif
/* Optional: patch.py --ppm. The time chip has its own crystal, without any adjustment. How many 0.1 ppm
 * (0.1 ppm = 0.26 s per month) it is fast (+) or slow (-), different for every clock. */
#ifndef RTC_PPM_X10
#define RTC_PPM_X10      0
#endif
/* Optional: patch.py --summer-time. Central European Time: on the last Sunday of March 2:00 becomes
 * 3:00, on the last Sunday of October 3:00 becomes 2:00. */
#ifndef SUMMER_TIME
#define SUMMER_TIME      0
#endif
#define RTC_STEPS        (RTC_PPM_X10 || SUMMER_TIME)     /* the time chip gets moved now and then */

/* Length of the display's waveform, about 100 frames/s. Stock: 92 and 30; with a phone connected 40
 * and 40. The ink moves faster when it is warm. Ghost of an erased digit, measured with a camera at
 * 25 degrees, in % of the contrast: 92 frames to white -0.6, 76 +0.4, 62 +1.4 (not to be seen), 50 +2.6
 * (faint), 40 +4.2. So few frames when it is warm keep it as faint as 92 when it is cool. */
#ifndef WHITE_FRAMES
#define WHITE_FRAMES     92
#define BLACK_FRAMES     30
#endif
#ifndef WHITE_WARM
#define WHITE_WARM       62
#endif
#define COOL             1700    /* 0.01 degrees: up to here WHITE_FRAMES, then evenly fewer, */
#define WARM             2500    /* from here on WHITE_WARM */

struct tm8 { uint8_t year, month, day, wday, hour, min, sec, pad; uint32_t now; };
struct clock { uint8_t sync_armed, timer, valid, pad; struct tm8 t; };
enum { D_BLINK = 8, D_HOUR = 15, D_MIN = 16, D_SEC = 17, D_FULL = 18, D_BUSY = 20, D_MODE = 22, D_TIMER = 23, D_AGAIN = 24 };

#ifdef HOST_TEST
#include "hooks_mock.h"
#define IN(area)
#else
#define IN(area) __attribute__((section(".text." #area)))   /* code runs from RAM: writable, retained */
#define R16(a)       (*(volatile uint16_t *)(a))
#define CLOCK        ((volatile struct clock *)0x07FD4654)
#define PENDING_TIME (*(volatile uint32_t *)0x07FD4600)   /* written by the phone, applied later */
#define ZONE         (*(volatile int16_t *)0x07FD4688)    /* minutes, some apps set it: shown is time chip + zone */
#define DISP         ((volatile uint8_t *)0x07FD46D0)
#define TEMP_X100    (*(volatile int16_t *)0x07FD45FA)
#define HUMIDITY     (*(volatile uint8_t *)0x07FD45EB)
#define BATTERY      (*(volatile uint8_t *)0x07FD4624)
#define STOCK_ADV    ((volatile uint8_t *)0x07FD4628)     /* the stock packet, after the flags */
#define AIR          ((volatile uint8_t *)0x07FD693A)     /* the packet the radio sends, with flags */
/* The Bluetooth controller's plan for the next transmission. It adds the interval (offset 0x6C) to the
 * time of the last one; 0 at offset 0x7E: this is a transmission, not a connection. */
#define ADV_EVENT    (*(volatile uint8_t *volatile *)0x07FD79BC)
#define AIR_HEADER   (*(volatile uint16_t *)0x07FD601A)   /* its type (low 4 bits), address type, length */
#define KIND         (*(volatile uint8_t *)0x07FD1A4C)    /* of display: 0 = WF, 1 = LN, 2 = W2, 3 = W3, 6 = A1 */
#define DISPLAY_BUSY (!(R16(0x50003000) & 0x80))          /* P0_7; the stock firmware reads it only for A1 */
#define SECOND_PASS  (*(volatile uint8_t *)0x07FD1A4D)    /* WF, W2, W3: a full refresh shows the picture inverted first (0), then right (1) */
#define WATCHDOG     R16(0x50003100)                      /* x 10 ms until it restarts the clock */

#define FN(type, addr) ((type)((addr) | 1))
#define unpack_time   FN(void (*)(uint32_t, volatile struct tm8 *), 0x07FC9026)
#define rtc_sync      FN(void (*)(void), 0x07FC8F8C)
#define rtc_write     FN(void (*)(uint32_t), 0x07FC8F2C)
#define sensor_busy   FN(int (*)(void), 0x07FC9482)
#define every_tick    FN(void (*)(volatile struct tm8 *), 0x07FC8180)
#define new_values    FN(void (*)(const uint8_t *), 0x07FC8270)
#define display_task  FN(int (*)(void), 0x07FCADD6)
#define build_content FN(void (*)(void), 0x07FCA922)
#define send_content  FN(void (*)(void *), 0x07FCB3D0)
#define CONTENT       ((void *)0x07FD4700)
#define display_reset FN(void (*)(void), 0x07FCB82A)
#define stock_wait    FN(void (*)(uint32_t), 0x07FCC33E)  /* x 1 ms, awake */
#define display_power FN(void (*)(void), 0x07FCB8C4)      /* its charge pump on */
#define SHOWN         ((const uint8_t *)0x07FD472D)       /* the last picture: 17 bytes, 1 = black */
#define WAVEFORM      ((uint8_t *)0x07FD0146)             /* 5 tables of 15 bytes */
#define send_settings FN(void (*)(void), 0x07FCB226)      /* with the waveform */
#define timer_start   FN(uint8_t (*)(uint32_t, void (*)(void)), 0x07FC3DC0)   /* x 10 ms */
#define timer_cancel  FN(void (*)(uint8_t), 0x07FC3E00)
#define task_state    FN(int (*)(int), 0x07F1BF1A)
#define set_adv_data  FN(int (*)(const uint8_t *, int, const uint8_t *, int), 0x07FC5032)
#define flash_wake    FN(void (*)(void), 0x07FC1C22)
#define flash_sleep   FN(void (*)(int), 0x07FC4E12)
#define flash_bus_off FN(void (*)(void), 0x07FC18C8)
#define VERSION_MARK  ((volatile uint8_t *)0x07FC3F68)      /* "LL0017", from patch.py; "Lt0017" on trial */
#define flash_init    FN(void (*)(void), 0x07FC4D0A)
#define flash_write   FN(int (*)(const void *, uint32_t, uint32_t), 0x07FC1B9C)
#define stock_pads    FN(void (*)(void), 0x07FCA488)
#define divide        FN(int (*)(int, int), 0x07F1DFE4)
#define stock_restart FN(void (*)(void), 0x07FC0584)      /* what the watchdog does: a restart from the beginning */
#endif

/* Displays whose full refresh repeats the last picture: WF, W2 and W3 need an update before it, see draw() */
enum { WF, LN, W2, W3, A1 = 6 };
#define UPDATE_FIRST ((1 << WF | 1 << W2 | 1 << W3) >> KIND & 1)

#define NOTHING 0xFFFF
#define TICKS(frames) ((frames) * 102 / 100 + 5)          /* x 10 ms, estimate */
#define WF_TAKES 120                                      /* measured by hsw, see wf_wait() */
_Static_assert(!((WHITE_FRAMES | WHITE_WARM | BLACK_FRAMES) & 1), "even numbers of frames only");
enum { BOTH, WHITEN, BLACKEN, ON_WF };                    /* what an update does */
static struct {
	void (*next)(void);      /* display_wait(): what follows */
	uint16_t shown;          /* hour and minute on the display */
	uint8_t step;            /* seconds until the next heartbeat */
	uint8_t want_sync, draw_waits, mute, running;
	uint8_t refresh[4];      /* how long the display takes, x 10 ms, learned. LN: with WHITE_FRAMES, for BOTH, WHITEN, BLACKEN. WF: the last one */
	uint8_t kind, learn, polls, polls_left, tries;
	uint8_t open;            /* so many more minutes it is easy to connect */
	uint8_t adv[23];
	uint8_t less;            /* LN: so much less this time, frames left out. Behind adv: the code for adv stays shorter */
#if SUMMER_TIME
	uint8_t autumn;          /* already 3:00 -> 2:00 tonight */
#endif
#if RTC_STEPS
	uint8_t rtc_polls;
#endif
	uint8_t again;           /* timer for the display A1 */
	uint8_t a1_takes;        /* how long A1 takes, x 10 ms, learned */
#if RTC_PPM_X10
	int32_t rtc_error;       /* of the time chip since the last correction, x 0.1 us */
#endif
} s IN(d.state) = { .shown = NOTHING, .step = 1,
                 .open = 10, .a1_takes = 69,
                 .refresh = { TICKS(WHITE_FRAMES + BLACK_FRAMES), TICKS(WHITE_FRAMES), TICKS(BLACK_FRAMES), WF_TAKES } };

/* Does the flash memory chip have to be sent to sleep? The careful variant of starter.c keeps this at 0. */
uint8_t flash_awake IN(f.awake) = 1;

/* Set by starter.c after an installation: where in the flash memory to confirm it. */
uint32_t trial IN(f.trial);

void epd_send(uint32_t is_data, uint32_t byte);

static int connected(void) { return task_state(4) == 3; }
static uint32_t now(void) { return DISP[D_HOUR] << 8 | DISP[D_MIN]; }

/* The clock lives on this timer. None free: start from the beginning, like the stock firmware. */
IN(d) __attribute__((noinline)) static void later(uint32_t ticks, void (*then)(void))
{
	if (!(CLOCK->timer = timer_start(ticks, then)))
		stock_restart();
}

/* ------------------------------------------------------------------ once a minute */
static int easy_to_connect(void)
{
	uint32_t m = CLOCK->t.min;

	return s.open || m == 0 || m == 30;
}

IN(f) __attribute__((noinline)) static void set_interval(void)
{
	volatile uint8_t *e = ADV_EVENT;

	if (task_state(4) != 2 || !e || e[0x7E])       /* not transmitting */
		return;
	volatile uint16_t *interval = (volatile uint16_t *)(e + 0x6C);
	if (*interval == ADV_SLOTS || *interval == ADV_FAST)
		*interval = easy_to_connect() ? ADV_FAST : ADV_SLOTS;
}

#if SUMMER_TIME
/* Does the next minute begin an hour that does not exist (March), or that comes a second time (October)? */
IN(f) __attribute__((noinline)) static int32_t hour_shift(void)
{
	struct tm8 next;

	unpack_time(CLOCK->t.now + 60 * (1 + ZONE), &next);
	if (next.hour > 3)
		s.autumn = 0;
	if (next.wday || next.day < 25)       /* both months have 31 days: the last Sunday */
		return 0;
	if (next.month == 3 && next.hour == 2)
		return 3600;
	if (next.month == 10 && next.hour == 3 && !s.autumn)
		return -3600;
	return 0;
}
#endif

#if RTC_STEPS
#define ONE_SECOND 10000000
#define LATE       80000            /* measured: 8 ms from the change until the chip is written */
void heartbeat(void);

/* When the error of the time chip has added up to one second, move the chip by one second: about once
 * a day at 11 ppm. The hour of summer time is added in the same way, in the minute before the change.
 * Writing the chip's seconds also restarts its fraction of a second, so look every 10 ms and do it
 * right after a change. Second 31: the minutes do not change meanwhile. The stock firmware does not notice
 * when reading the chip fails, so the time must have gone on by exactly one second before anything is written. */
IN(f) void correct_rtc(void)
{
	volatile struct clock *c = CLOCK;
	uint32_t before = c->t.now;
	int32_t add = 0;

	rtc_sync();                       /* reads the chip */
	if (c->t.now != before + 1 && --s.rtc_polls) {
		later(1, correct_rtc);
		return;
	}
#if RTC_PPM_X10
	if (s.rtc_error >= ONE_SECOND) {
		s.rtc_error -= RTC_PPM_X10 < 0 ? ONE_SECOND - LATE : ONE_SECOND + LATE;
		add = RTC_PPM_X10 < 0 ? 1 : -1;
	}
#endif
	if (c->t.now == before + 1) {     /* otherwise it stands still */
#if SUMMER_TIME
		int32_t hour = hour_shift();
		if (hour < 0)
			s.autumn = 1;
		add += hour;
#endif
		rtc_write(c->t.now + add);
		rtc_sync();
	}
	s.step = 60 - c->t.sec;
	later(s.step * 100, heartbeat);
}

IN(f) __attribute__((noinline)) static int rtc_step_due(void)
{
#if SUMMER_TIME
	if (hour_shift())
		return 1;
#endif
#if RTC_PPM_X10
	if (s.rtc_error >= ONE_SECOND)
		return 1;
#endif
	return 0;
}
#endif

/* In place of a debug message: a phone has set the time. The stock firmware passes it on to the time chip right after this.
 * Bluetooth and the program work, so an installation on trial may stay. */
IN(f) void on_time_set(void)
{
	static const uint8_t mark = 0;

#if RTC_PPM_X10
	s.rtc_error = 0;
#endif
	if (!trial)
		return;
	flash_init();
	if (flash_write(&mark, trial, 1) == 1)
		VERSION_MARK[1] = 'L';
	trial = 0;
}

IN(f) void heartbeat(void)
{
	volatile struct clock *c = CLOCK;

	s.running = 1;
	if (connected())
		s.open = 10;
	else if (s.step > 1 && s.open)
		s.open--;
	unpack_time(c->t.now + s.step, &c->t);            /* also stores the new time */
	if (c->t.min == 29 || c->t.min == 59 || s.want_sync) {
		if ((c->sync_armed || s.want_sync) && !sensor_busy()) {
			c->sync_armed = s.want_sync = 0;
			rtc_sync();
		}
	} else {
		c->sync_armed = 1;
	}
#if RTC_PPM_X10
	s.rtc_error += s.step * (RTC_PPM_X10 < 0 ? -RTC_PPM_X10 : RTC_PPM_X10);
#endif
	every_tick(&c->t);
	set_interval();

	/* WF, W2, W3: in second 1 of the minutes 0 and 30 the stock firmware asks for a full refresh. Stay until it has started. */
	if (connected() || PENDING_TIME || s.want_sync || (s.draw_waits ? UPDATE_FIRST : now() != s.shown || (UPDATE_FIRST && DISP[D_FULL]))) {
		s.step = 1;
	} else {
		s.step = 60 - c->t.sec;
#if RTC_STEPS
		if (c->t.sec <= 31 && rtc_step_due())
			s.step = 31 - c->t.sec;       /* stop over to move the time chip, 0: now */
#endif
	}
	/* The stock firmware leaves the flash memory chip in standby for good: 2.9 uA */
	if (flash_awake && !connected()) {
		flash_sleep(0);
		flash_bus_off();
		flash_awake = 0;
	}
#if RTC_STEPS
	if (!s.step) {
		rtc_sync();
		s.rtc_polls = 250;
		later(1, correct_rtc);
		return;
	}
#endif
	later(s.step * 100, heartbeat);
}

/* In place of the "connected" debug text: leave the long pause, take the exact time from the RTC. */
IN(a) void on_connect(void)
{
	timer_cancel(CLOCK->timer);
	if (sensor_busy())
		s.want_sync = 1;
	else
		rtc_sync();
	s.step = 1;
	later(100, heartbeat);
}

/* Every access to the flash memory starts here. */
IN(a) void on_flash_wake(void)
{
	flash_awake = 1;
	flash_wake();
}

/* ------------------------------------------------------------------------ display
 * Clocks were built with several displays, with three drivers in the stock firmware. The one of LN is shortened here, the
 * others stay as they are (A1; WF, W2 and W3, with the pins of LN), only the waiting is shorter for A1 and WF. Another difference is the full refresh. LN: shows the stored picture, which can be renewed before. A1: shows the last picture and then the new one.
 * WF, W2, W3: shows the last picture, so they need an update first, as the stock firmware does it for all of them. */

IN(b) static void draw(void)
{
	volatile uint8_t *d = DISP;

	if (s.shown != now()) {
		if (UPDATE_FIRST)
			d[D_FULL] = 0;            /* first the new picture. The stock firmware asks for the refresh in second 1 */
		else if ((d[D_MIN] == 0 || d[D_MIN] == 30) && s.shown != NOTHING)
			d[D_FULL] = 1;            /* stock: a normal update first, then this one */
	}
	if (d[D_FULL]) {
		s.mute = 1;
		build_content();
		if (KIND == LN)
			send_content(CONTENT);
		s.mute = 0;
	}
	display_task();
	if (d[D_BUSY])
		s.shown = now();
}

/* In place of the display task: one update per minute with everything that changed. */
IN(a) void display_gate(void)
{
	volatile uint8_t *d = DISP;

	if (connected() || d[D_BLINK] || d[D_MODE]) {
		display_task();
		return;
	}
	s.draw_waits = 0;
	if (d[D_BUSY] || (now() == s.shown && !d[D_FULL]))
		return;
#if NIGHT_STEP_MIN
	uint32_t t = now(), m = d[D_MIN];
	while (m >= NIGHT_STEP_MIN)
		m -= NIGHT_STEP_MIN;
	if (m && t - (NIGHT_START_HOUR << 8) < (NIGHT_END_HOUR - NIGHT_START_HOUR) << 8 && t == s.shown + 1u) {
		s.shown = t;                  /* not when the time was just set */
		return;
	}
#endif
	if (sensor_busy())
		s.draw_waits = 1;             /* 20 ms, then on_values() draws the new values */
	else
		draw();
}

/* Frames to white: fewer when it is warm. */
IN(a) __attribute__((noinline)) static uint32_t white_frames(uint32_t white)
{
	enum { MOST = WHITE_FRAMES - WHITE_WARM, SLOPE = (MOST * 1024 + WARM - COOL - 1) / (WARM - COOL) };
	int32_t t = TEMP_X100 - COOL;
	uint32_t less = 0;

	if (white && t > 0)
		less = (t >= WARM - COOL ? MOST : (uint32_t)t * SLOPE >> 10) & ~1u;
	s.less = less;
	return WHITE_FRAMES - less;
}

/* In place of switching the display on for a normal update. At less than about 2.3 V the display's own
 * chip gets stuck after one or two updates and ignores all others, also when the voltage is back,
 * until a reset: with the stock firmware the time stands still until the next full refresh. With a
 * reset every time the display works down to 2.1 V. */
IN(a) void display_on(void)
{
	display_reset();
	display_power();
}

/* This chip compares every new picture with the last one and drives what differs. After a reset, or
 * a gap in the supply that the clock survived, it believes that everything was black, and nothing
 * would turn black. Tell it the last picture every time. */
IN(a) __attribute__((noinline)) static void send_shown(void)
{
	epd_send(0, 0x1C);
	for (uint32_t i = 0; i < 17; i++)
		epd_send(1, SHOWN[i] ^ 0xFF);     /* 0 = black */
	epd_send(1, 0x80);
}

/* In place of sending the waveform for a normal update. Segments turn white in one part of it
 * and black in another. The display's charge pump takes its 0.17 mA all the time, whether a
 * segment needs that part or not: leave out what this picture does not need. */
IN(e) void send_waveform(const uint8_t *picture)
{
	uint8_t *t = WAVEFORM;
	uint32_t white = 0, black = 0, frames, third;

	for (uint32_t i = 0; i < 17; i++) {
		white |= SHOWN[i] & ~picture[i];
		black |= picture[i] & ~SHOWN[i];
	}
	s.kind = white ? black ? BOTH : WHITEN : BLACKEN;
	frames = white_frames(white);
	third = (frames + 1) * 171 >> 9;      /* (frames + 1) / 3 */
	/* Tables: common electrode, unchanged, to white, to black, unchanged segments. Each byte:
	 * 0x40 = +, 0x80 = -, plus the number of frames. Bytes 2 and 5 are repeat counts. */
	for (uint32_t i = 0; i < 5; i++, t += 15) {
		uint32_t w = i == 2 ? 0x80 : 0x40;
		uint32_t b = i == 3 ? 0x40 : 0x80;
		t[3] = t[4] = t[5] = 0;
		if (white && black) {             /* the stock waveform, white part shorter when warm */
			t[0] = w | (frames - 2 * third);
			t[1] = b | BLACK_FRAMES;
			t[3] = t[4] = w | third;
			t[5] = 1;
		} else {
			t[0] = t[1] = white ? w | frames / 2 : b | BLACK_FRAMES / 2;
		}
	}
	send_settings();
	send_shown();
	epd_send(0, 0x18);                    /* the picture follows */
}

/* LN and WF: the display tells when it is ready. The stock firmware waits longer, with the charge pump
 * running. Look when it was ready the last time, then every 10 ms. */
IN(b) static void poll(void)
{
	/* never much shorter than normal, even if the busy line fails */
	static const uint8_t least[4] = { TICKS(WHITE_FRAMES + BLACK_FRAMES) * 7 / 8, TICKS(WHITE_FRAMES) * 7 / 8, TICKS(BLACK_FRAMES) * 7 / 8, WF_TAKES * 7 / 8 };
	uint8_t *r = &s.refresh[s.kind];

	if (DISPLAY_BUSY && s.polls_left) {
		s.polls++; s.polls_left--;
		DISP[D_TIMER] = timer_start(1, poll);
		return;
	}
	if (s.learn) {
		*r += s.polls;
		if (!s.polls && ++s.tries == 7) { /* now and then: is it faster by now? */
			s.tries = 0;
			if (*r > least[s.kind])
				--*r;
		}
	}
	s.next();
}

IN(b) uint8_t display_wait(uint32_t ticks, void (*next)(void))
{
	if (connected())
		return timer_start(ticks, next);
	s.learn = ticks == 150;           /* otherwise 350: full refresh */
	uint32_t first = s.learn ? s.refresh[s.kind] - s.less : 290;
	if (first > ticks)                /* never longer than the stock firmware */
		first = ticks;
	s.next = next;
	s.polls = 0;
	s.polls_left = ticks - first;
	return timer_start(first, poll);
}

/* After switching the display off there is nothing left to wait for. */
IN(b) uint8_t display_done(uint32_t ticks, void (*next)(void))
{
	if (DISP[D_AGAIN] || connected())
		return timer_start(ticks, next);
	next();
	return 0;
}

/* ------------------------------------------------------------------- transmissions */
IN(c) static void transmit_values(void)
{
	uint8_t *a = s.adv;
	int t = divide(TEMP_X100, 10);
	uint32_t h = HUMIDITY * 10, n = 23;

	if (task_state(4) != 2)           /* not advertising */
		return;
	for (uint32_t i = 1; i < 16; i++) /* service data, device type, counter, address, capability */
		a[i] = STOCK_ADV[i + 4];
	a[8] = s.adv[0] ? AIR[11] + 1 : a[8];
	a[17] = 0x10;
	if ((DISP[D_MIN] & 15) == 5) {    /* now and then the battery, otherwise both values */
		a[16] = 0x0A; a[18] = 1; a[19] = BATTERY;
		n = 20;
	} else {
		a[16] = 0x0D; a[18] = 4; a[19] = t; a[20] = t >> 8; a[21] = h; a[22] = h >> 8;
	}
	a[0] = n - 1;
	set_adv_data(a, n, 0, 0);
}

/* In place of the handler for new sensor values. */
IN(c) void on_values(const uint8_t *v)
{
	new_values(v);
	transmit_values();
	if (s.draw_waits) {
		s.draw_waits = 0;
		draw();
	}
}

#if RARE_CONNECT
/* Type 0: the clock listens after each radio channel whether somebody wants to connect.
 * Type 2: receivers know that they cannot, and the radio stays off. */
IN(f) __attribute__((noinline)) static void set_type(void)
{
	AIR_HEADER = (AIR_HEADER & ~15) | (easy_to_connect() ? 0 : 2);
}
#endif

#ifndef HOST_TEST
/* --------------------------------------------------------- close to the hardware */
/* Pins after every wake-up. The stock firmware also runs a display reset sequence here, whose
 * pulses never reach the display. Receivers drop repeated packets: count every transmission. */
IN(d) void pads(void)
{
	if (!s.running) {
		stock_pads();
		return;
	}
	/*        LN              A1
	 * P1_0   select, high    data, low
	 * P1_1   high            clock, high
	 * P2_2   reset, high     select, high
	 * P2_3   data, low       low
	 * P2_4   clock, low      reset, high
	 * P0_7   ready           ready */
	uint32_t a1 = KIND >> 2;          /* LN 0, A1 1 */
	volatile uint16_t *p0 = (volatile uint16_t *)0x50003000;
	volatile uint8_t *air = AIR;
	__asm__("" : "+r"(p0), "+r"(air));     /* two addresses instead of one for each register: shorter */
	volatile uint16_t *p1 = p0 + 0x10, *p2 = p0 + 0x20;
	p1[1] = 3 - a1;                   /* high */
	p1[2] = a1;                       /* low */
	p2[1] = 4 + (a1 << 4);
	p2[2] = 0x18 - (a1 << 4);
	p1[3] = p1[4] = p2[5] = p2[6] = p2[7] = 0x300;     /* outputs */
	p0[10] = 0;                       /* input */
	if (air[4] == 0x16 && air[5] == 0x95 && air[6] == 0xFE) {
		air[11]++;
#if RARE_CONNECT
		set_type();
#endif
	}
}

/* In place of what the stock firmware does when the program hangs (watchdog) or fails: a note for starter.c, then the
 * restart. frame: the registers at that moment. NOTE_AT: a text that nobody needs any more, the next start loads it again. */
IN(f) void on_crash(const uint32_t *frame)
{
	volatile uint32_t *note = (volatile uint32_t *)NOTE_AT;

	note[1] = frame[6];               /* here it was */
	note[2] = frame[5];               /* called from there */
	note[0] = NOTE;
	stock_restart();
}

/* ------------------------------------------------------------------------ display A1
 * An update ends when the display is ready, after about 0.7 s. The first build of the stock firmware switches the charge pump off
 * after 1.5 s, the second one looks every 30 ms. Each look wakes the chip up, together that costs more than the pump. Here: look
 * when it was ready the last time, then every 10 ms. A full refresh takes longer, then the looks get rarer. */
IN(a1) uint8_t a1_first(uint32_t ticks, void (*look)(void))
{
	(void)ticks;
	if (s.polls) {                    /* the last time it was not ready at the first look. Not too much at once: it may have been a full refresh */
		s.a1_takes += s.polls < 4 ? s.polls : 4;
		if (s.a1_takes > 200)
			s.a1_takes = 200;
	} else if (++s.tries == 4) {      /* now and then: is it faster by now? */
		s.tries = 0;
		if (s.a1_takes > 40)
			s.a1_takes--;
	}
	s.polls = 0;
	return timer_start(s.a1_takes, look);
}
IN(a1) uint8_t a1_next(uint32_t ticks, void (*look)(void))
{
	(void)ticks;
	uint32_t n = s.polls;

	if (n < 200)
		s.polls++;
	return timer_start(n < 8 ? 1 : n, look);
}

/* Every update starts with two commands after each of which the stock firmware waits 10 ms, awake. Here only while the display
 * is busy. The picture follows 100 ms later anyway. */
IN(a1) void a1_wait(uint32_t ms)
{
	if (!s.running)                   /* batteries just inserted */
		stock_wait(ms);
	else
		for (uint32_t n = 14000; DISPLAY_BUSY && n; n--)
			;
}

IN(a2) static void a1_again(void);
#if A1_STEPS
/* The second build loses a new picture that comes while the display is still busy with the last one (it starts a timer without
 * a function then). Here the new one waits. A1_SHOW, A1_PICTURE, A1_OFF: from patch.py */
static void a1_again(void)
{
	s.again = 0;
	((void (*)(const uint8_t *))(A1_SHOW | 1))((const uint8_t *)A1_PICTURE);
}
IN(a2) void a1_later(const uint8_t *picture)
{
	for (uint32_t i = 0; i < 17; i++)
		((volatile uint8_t *)A1_PICTURE)[i] = picture[i];
	if (s.again)
		timer_cancel(s.again);
	s.again = timer_start(10, a1_again);
}
#else
/* The first build looks only once. If the display is not ready then, the pump runs until the next update. Here it looks again. */
static void a1_again(void)
{
	s.again = 0;
	((void (*)(void))(A1_OFF | 1))();
}
IN(a2) void a1_later(const char *message)
{
	(void)message;
	if (s.again)
		timer_cancel(s.again);
	s.again = a1_next(0, a1_again);
}
/* Before a picture the first build waits for the display without end, so until the watchdog restarts the clock. Here for some seconds. */
IN(f) void a1_ready(void)
{
	for (uint32_t n = 3000000; DISPLAY_BUSY && n; n--)
		WATCHDOG = 200;
}
#endif

/* ------------------------------------------------------------------------ display WF
 * Version 1.1.2_0087 of the stock firmware waited 2 s after a picture and 2.5 and 2 s in a full refresh. 1.1.2_0097 waits 2.5 s and
 * twice 4 s, with the same waveform: as long as W2 needs. hsw has measured a real WF (github.com/hsw/LYWSD02-open): busy for 1.2 s, in a
 * full refresh for 2.45 and 1.5 s, on the same line as LN. Here: off as soon as it says that it is ready, at the latest when 1.1.2_0097
 * would do it. */
IN(w) uint8_t wf_wait(uint32_t ticks, void (*next)(void))
{
	if (KIND != WF || connected())    /* nobody has measured W2 and W3 */
		return timer_start(ticks, next);
	uint32_t first = SECOND_PASS ? 145 : 240, n = 3000;

	s.kind = ON_WF;
	s.learn = ticks == 250;           /* otherwise 400: full refresh */
	if (s.learn)
		first = s.refresh[ON_WF];
	while (!DISPLAY_BUSY)             /* it says "busy" at once. If not, this line does not work here: the time of 1.1.2_0087 */
		if (!--n) {
			first = s.learn ? 200 : ticks;
			s.learn = 0;
			break;
		}
	s.next = next;
	s.polls = 0;
	s.polls_left = ticks - first;     /* at most 255 */
	return timer_start(first, poll);
}

/* LN: 9 bits to the display, the first says "data". The stock routine needs 0.3 ms for this. */
IN(epd) void epd_send(uint32_t is_data, uint32_t byte)
{
	volatile uint16_t *p2 = (volatile uint16_t *)0x50003040;
	uint32_t v = (is_data << 8 | byte) << 23;

	if (s.mute)
		return;
	R16(0x50003024) = 1;              /* select */
	for (int i = 9; i; i--) {
		if (v >> 31) p2[1] = 8; else p2[2] = 8;
		p2[1] = 16;                   /* clock up: the display takes the bit */
		v <<= 1;
		p2[2] = 16;
	}
	R16(0x50003022) = 1;
}
#endif
