/* The real hooks.c against a model of the stock firmware, its sensor, display, RTC and flash memory.
 * Several simulated days in steps of 10 ms. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>
#define HOST_TEST
#ifndef SEED
#define SEED 3
#endif
#include "../da14585/hooks.c"

volatile uint16_t air_header = 0x1D40; volatile uint8_t *volatile adv_event; static union { uint8_t b[0x80]; uint16_t h[0x40]; } event;      /* the controller's plan */
volatile struct clock clk; volatile uint32_t pending; volatile int16_t zone; volatile uint8_t disp[48], air[34], stock_adv[25];
volatile int16_t temp_x100; volatile uint8_t humidity, battery = 77;
static uint64_t t10; static double rtc_off, drift;                  /* time in 10 ms steps; RTC = time + rtc_off */
static int conn, sens, awake, flash_on = 1, flash_uses, fails;
static struct { uint64_t due; void (*f)(void); } tm[8];
uint8_t shown[17], waveform[75]; static uint8_t next_pic[17], panel[17], settings[75];
static uint64_t line_until, pump_on, pump_time, flash_since; static int pump, kind, sent; static double frame_ms = 10.2;
static int kinds[4], frames_sum;
static int wakes, updates, fulls, late, syncs, longest_pump, stale_values, packets, batt; static uint8_t last_cnt;
#define CHECK(c, ...) do { if (!(c)) { if (fails++ < 12) { printf("FAIL %.2f s: ", t10 / 100.0); printf(__VA_ARGS__); puts(""); } } } while (0)
static void sleep_mode(int on) { awake = !on; }
static uint32_t rtc(void) { return (uint32_t)(t10 / 100.0 + rtc_off); }

/* ---- timers, clock */
#if RTC_STEPS
static int is_correction(void (*f)(void)) { return f == correct_rtc; }
#else
static int is_correction(void (*f)(void)) { (void)f; return 0; }
#endif
uint8_t timer_start(uint32_t d, void (*f)(void)) { CHECK(d >= 1 && d <= 6000, "delay %u", d); for (int i = 1; i < 8; i++) if (!tm[i].f) { tm[i].f = f; tm[i].due = t10 + d; return i; } CHECK(0, "no timer left"); return 0; }
void stock_restart(void) { CHECK(0, "restarts"); }
void timer_cancel(uint8_t h) { CHECK(h && (tm[h].f == heartbeat || is_correction(tm[h].f)), "cancels the wrong timer %d", h); tm[h].f = 0; }
void unpack_time(uint32_t n, volatile struct tm8 *p) { struct tm d; time_t t = n; gmtime_r(&t, &d); p->now = n; p->sec = d.tm_sec; p->min = d.tm_min; p->hour = d.tm_hour; p->day = d.tm_mday; p->wday = d.tm_wday; p->month = d.tm_mon + 1; p->year = d.tm_year % 100; }
static void sensor_done(void);
static int polling, faults, read_errors; static uint64_t last_error;                              /* reading the chip fails now and then while correct_rtc() waits */
void rtc_sync(void) { syncs++; if (polling && faults && rand() % 60 == 0) { read_errors++; last_error = t10; unpack_time(rand() % 3 ? rtc() + 2 + rand() % 400000000 : rand() % 2 ? 0x83AA7E80 : 0, &clk.t); return; } for (int i = 1; i < 8; i++) if (tm[i].f == sensor_done) { tm[i].f = 0; sens = 0; sleep_mode(1); } unpack_time(rtc(), &clk.t); }
int task_state(int x) { (void)x; return conn ? 3 : 2; }
static int moves, shifts;                                             /* the time chip moved by one second (--ppm), by one hour (--summer-time) */
void rtc_write(uint32_t v)
{
	polling = 0; int d = (int)(v - rtc()), hour = d > 1800 ? 3600 : d < -1800 ? -3600 : 0, one = d - hour, sec = rtc() % 60; double fraction = t10 / 100.0 + rtc_off - rtc();
	CHECK((one ? RTC_PPM_X10 && one == (RTC_PPM_X10 < 0 ? 1 : -1) : hour != 0) && (SUMMER_TIME || !hour), "time chip moved by %d s", d); CHECK(sec >= 28 && sec <= 34, "moved at second %d", sec);
	CHECK(fraction < 0.025, "moved %.2f s after the change", fraction); rtc_off = v - t10 / 100.0; moves += one != 0; shifts += hour != 0;         /* writing the seconds restarts the fraction */
}

/* ---- sensor */
int sensor_busy(void) { return sens; }
static void sensor_done(void) { uint8_t v[3] = { 0 }; sens = 0; sleep_mode(1); on_values(v); }
static void apply_time(void);
void new_values(const uint8_t *v) { (void)v; apply_time(); temp_x100 = -500 + (int)(t10 / 6000 % 4000) * 3; humidity = t10 / 6000 % 100; }

/* ---- flash memory */
void flash_wake(void) { if (!flash_on) flash_since = t10; flash_on = 1; }
void flash_sleep(int x) { CHECK(x == 0, "mode %d", x); CHECK(!conn, "flash put to sleep during a connection"); on_flash_wake(); flash_on = 0; }
void flash_bus_off(void) { }
void flash_init(void) { on_flash_wake(); }
volatile uint8_t version_mark[6] = "Lt0014"; static int confirmed;
int flash_write(const void *p, uint32_t a, uint32_t n) { CHECK(flash_on && n == 1 && !*(const uint8_t *)p && a == 0x1FFF0, "writes %u bytes to %x", n, a); CHECK(conn, "nobody has set the time"); confirmed++; return 1; }

/* ---- transmissions */
int set_adv_data(const uint8_t *a, int n, const uint8_t *b, int m)
{
	CHECK(!conn && !b && !m && n + 3 <= 31, "bad call, %d bytes", n);
	CHECK(a[0] == n - 1 && a[1] == 0x16 && a[2] == 0x95 && a[3] == 0xFE && a[4] == 0x70 && a[5] == 0x20 && a[6] == 0x5B && a[7] == 4, "header");
	CHECK(!memcmp(a + 9, "ADDRES", 6) && a[15] == 9 && a[17] == 0x10 && a[18] == n - 19, "fields");
	CHECK(a[8] != last_cnt || !packets, "counter stands still"); packets++;
	if (a[16] == 0x0D) CHECK(n == 23 && (int16_t)(a[19] | a[20] << 8) == temp_x100 / 10 && (a[21] | a[22] << 8) == humidity * 10, "values");
	else { batt++; CHECK(a[16] == 0x0A && n == 20 && a[19] == battery, "battery"); }
	for (int i = 0; i < n; i++) air[3 + i] = a[i];
	return 0;
}

/* ---- display: the stock state machine, the panel's busy line, its charge pump and its segments */
static void picture(uint8_t *p, int h, int m, int t100, int hum)       /* seven-segment digits */
{
	static const uint8_t seg[10] = { 0x3F, 6, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 7, 0x7F, 0x6F };
	int t = abs(t100 / 10), d[9] = { h / 10, h % 10, m / 10, m % 10, t / 100 % 10, t / 10 % 10, t % 10, hum / 10 % 10, hum % 10 };
	memset(p, 0, 17); for (int i = 0; i < 9; i++) p[i] = seg[d[i]]; p[9] = t100 < 0;
}
static int broken_line;                                                /* 1: always "ready", 2: always "busy" */
static uint8_t chip[17]; static int chip_at = -1, forgot, stuck, was_stuck;      /* the display's own chip: what it believes is shown; ignores everything until a reset */
void display_reset(void) { CHECK(!pump, "reset while switched on"); memset(chip, 0xFF, 17); stuck = 0; }      /* measured: it then believes that everything is black */
void display_power(void) { CHECK(!stuck, "switched on without a reset"); }
int busy_line(void) { return broken_line ? broken_line == 2 : t10 < line_until; }
void send_settings(void) { memcpy(settings, waveform, 75); }           /* the display takes over the waveform */
void epd_send(uint32_t d, uint32_t b)                                  /* 1C: the last picture, 18: the new one follows; 0 = black */
{
	if (s.mute) return;
	if (!d && b == 0x1C) chip_at = 0;
	else if (d && chip_at >= 0 && chip_at < 17) chip[chip_at++] = ~b;
	else if (d && chip_at == 17 && b == 0x80) chip_at = -1;
	else { CHECK(!d && b == 0x18 && chip_at < 0, "sent %u %02x", d, b); sent++; }
}
static int drive(int table, int *frames)                               /* frames with voltage: + to black, - to white */
{
	int v = 0; *frames = 0;
	for (int g = 0; g < 15; g += 3) for (int r = 0; r < settings[g + 2]; r++) for (int k = 0; k < 2; k++) {
		int c = settings[g + k] >> 6, s2 = settings[table * 15 + g + k] >> 6, n = settings[g + k] & 63;
		CHECK((settings[table * 15 + g + k] & 63) == n && settings[table * 15 + g + 2] == settings[g + 2], "tables of different length"); *frames += n;
		if (s2 != c) v += s2 == 1 ? n : -n;
	}
	return v;
}
static void fin(void) { disp[D_BUSY] = 0; if (kind == 0) disp[10] = 1; }
static void after(void)
{
	if (t10 < line_until && broken_line != 1) { CHECK(0, "display switched off while busy: the pump stays on"); }
	else { int ms = (t10 - pump_on) * 10; pump = 0; pump_time += ms; if (ms > longest_pump) longest_pump = ms; }
	disp[D_TIMER] = display_done(10, fin);
}
/* as many frames as the ink needs to turn white: 92 up to 17 degrees, 62 from 25 degrees on, evenly in between */
static int white_enough(int n)
{
	double c = temp_x100 / 100., need = c <= 17 ? WHITE_FRAMES : c >= 25 ? WHITE_WARM : WHITE_FRAMES - (WHITE_FRAMES - WHITE_WARM) * (c - 17) / 8;
	return n > need - .5 && n < need + 2.1 && n % 2 == 0;
}
static void refresh(void)
{
	CHECK(t10 >= line_until || broken_line, "data sent before the pump is ready"); int ms = 3020;
	if (kind == 2) {                                               /* normal update: the panel does what the waveform says */
		static uint32_t lot = SEED; lot = lot * 1103515245 + 12345;
		if ((lot >> 16) % 40 == 1) { stuck = 1; was_stuck++; }           /* after this update: low voltage */
		if ((lot >> 16) % 40 == 0) { memset(chip, 0xFF, 17); forgot++; }      /* a gap in the supply that the clock survives and this chip does not: it believes everything is black */
		int n = 0, f; send_waveform(next_pic); CHECK(sent == 1, "picture command sent %d times", sent); sent = 0;
		CHECK(drive(1, &f) == 0 && drive(4, &f) == 0, "unchanged segments are driven");
		int w = drive(2, &f), b = drive(3, &n), nw = 0, nb = 0; CHECK(f == n, "length");
		for (int i = 0; i < 17; i++) {
			uint8_t to_w = chip[i] & ~next_pic[i], to_b = next_pic[i] & ~chip[i]; nw |= panel[i] & ~next_pic[i]; nb |= next_pic[i] & ~panel[i]; chip[i] = next_pic[i];
			if (white_enough(-w)) panel[i] &= ~to_w;
			if (b == BLACK_FRAMES) panel[i] |= to_b;
		}
		CHECK(!memcmp(panel, next_pic, 17), "segments left behind: white %d frames, black %d", w, b);
		CHECK(conn || f == (nw ? -w : 0) + (nb || !nw ? BLACK_FRAMES : 0), "%d frames, needed white %d black %d", f, !!nw, !!nb);
		kinds[!!nw * 2 + !!nb]++; frames_sum += f; memcpy(shown, next_pic, 17); ms = f * frame_ms + 50;
	} else { memcpy(panel, shown, 17); memcpy(chip, shown, 17); stuck = 0; }      /* the stock firmware resets the chip before */
	line_until = t10 + ms / 10; disp[D_TIMER] = display_wait(kind == 2 ? 150 : 350, after);
}
static void power(int k) { CHECK(t10 >= line_until || broken_line, "switched on while busy"); kind = k; if (k == 2) display_on(); disp[D_BUSY] = 1; if (!pump) pump_on = t10; pump = 1; line_until = t10 + 8; disp[D_TIMER] = timer_start(10, refresh); }
static void content(void) { picture(next_pic, disp[D_HOUR], disp[D_MIN], temp_x100, humidity); }
void build_content(void) { CHECK(s.mute, "not muted"); content(); }
void send_content(void *p) { (void)p; CHECK(s.mute, "not muted"); send_waveform(next_pic); sent = 0; memcpy(shown, next_pic, 17); }
int display_task(void)
{
	if (disp[D_BUSY]) return 0;
	if (disp[D_FULL]) { fulls++; disp[D_FULL] = 0; disp[10] = 1; power(3); }
	else if (disp[10]) { updates++; content(); power(2); disp[10] = 0; }
	return 1;
}
static double local_offset(void) { time_t u = t10 / 100; struct tm l; localtime_r(&u, &l); return l.tm_gmtoff - zone * 60; }      /* of the time chip from UTC */
void every_tick(volatile struct tm8 *p)                               /* order as in the stock firmware */
{
	if (p->sec % 6 == 0 && !sens) { sens = 1; sleep_mode(0); timer_start(2, sensor_done); }
	if (p->sec == 0 || disp[D_MIN] != p->min || disp[D_HOUR] != p->hour) disp[10] = 1;
	disp[D_HOUR] = p->hour; disp[D_MIN] = p->min; disp[D_SEC] = p->sec;
	if (p->sec == 1 && p->min % 30 == 0) disp[D_FULL] = 1;
	display_gate();
	if (p->sec == 0 && p->min == 0) { flash_uses++; on_flash_wake(); }   /* hourly record */
}
/* The stock firmware sets the time chip at once, or after the sensor. 1: the real local time */
static void apply_time(void)
{
	if (sens || !pending) return;
	rtc_off = pending == 1 ? (uint32_t)(t10 / 100.0 + local_offset()) - t10 / 100.0 : rtc_off + (double)pending - rtc(); pending = 0; rtc_sync();
}
static void phone_sets(uint32_t v) { pending = v; on_time_set(); apply_time(); }

static int max_wakes = 7, sent_packets, open_packets;
static uint64_t closed_from, transmit_at;                             /* end of the last connection or power-up; next transmission */
static void start_transmitting(void) { memset(&event, 0, sizeof event); event.h[0x6C / 2] = ADV_SLOTS; adv_event = event.b; transmit_at = t10 + 30; }
static uint32_t due(uint32_t m)                                        /* the minute to be shown; patch.py --night: only every few minutes from 1 to 6 */
{
	uint32_t h = m / 60 % 24, step = NIGHT_STEP_MIN && h >= 1 && h < 6 ? NIGHT_STEP_MIN : 1;
	return m - m % step;
}
static int real_time, connect_at = 1733, off_for;                      /* nights of --summer-time: simulated time is UTC, compare with the real local time */
static void run(double hours, const char *name, int connect_every, int quiet)
{
	uint64_t end = t10 + (uint64_t)(hours * 360000), c1 = 0; int wrong = 0, expected = 0; static uint8_t values[17];
	sent_packets = open_packets = 0;
	wakes = updates = fulls = late = syncs = longest_pump = stale_values = packets = batt = flash_uses = 0; pump_time = 0; frames_sum = 0; memset(kinds, 0, sizeof kinds);
	for (; t10 < end; t10++) {
		rtc_off += drift / 100;
		if (connect_every && t10 % (connect_every * 100) == (unsigned)connect_at) { conn = 1; c1 = t10 + 200 + rand() % 1200; event.b[0x7E] = 2; on_connect(); }      /* the plan is for a connection now */
		if (conn && t10 == c1 - 100 && rand() % 3 == 0) {
			if (!real_time) phone_sets(rtc() + rand() % 4000 - 2000);
			else if (fabs(rtc_off - local_offset()) < 60) phone_sets(1);      /* not in the half minute between the shift and the change */
		}
		if (real_time && t10 % 100 == 50 && fabs(rtc_off - local_offset()) > 1.6) {
			off_for++;                                                   /* a phone that is connected at second 31 puts the change off, or a reading that fails: then one minute later */
			CHECK(off_for < 60 || rtc() % 60 != 36 || conn || t10 - closed_from < 1000 || t10 - last_error < 1000, "missed an opportunity to change the hour");      /* it moves at second 31 of the minute before the change */
		}
		if (conn && t10 >= c1) { conn = 0; closed_from = t10; CHECK(event.h[0x6C / 2] == ADV_SLOTS || event.h[0x6C / 2] == ADV_FAST, "wrote into a connection"); start_transmitting(); }
		int w = 0;
		for (int i = 1; i < 8; i++) if (tm[i].f && t10 >= tm[i].due) { void (*f)(void) = tm[i].f; tm[i].f = 0; polling = is_correction(f); f(); polling = 0; w = 1; }
		wakes += w;
		int hb = 0; for (int i = 1; i < 8; i++) hb += tm[i].f && (tm[i].f == heartbeat || is_correction(tm[i].f));
		CHECK(hb == 1, "%d heartbeats", hb);
		if (!conn && t10 % 100 == 50 && rtc() % 60 == 8) {             /* 8 s into every minute */
			uint32_t m = rtc() / 60, d = due(m); uint8_t want[17]; int ok = 0;
			if (d == m) { expected++; picture(values, 0, 0, temp_x100, humidity); }
			for (uint32_t x = d; x <= (quiet ? d : m); x++) { picture(want, x / 60 % 24, x % 60, 0, 0); ok |= !memcmp(want, panel, 4); }
			if (!ok) wrong++;
			if (memcmp(values + 4, panel + 4, 13)) stale_values++;
			CHECK(!pump || t10 - pump_on < 400, "charge pump left on"); CHECK(!awake, "sleep left switched off");
			if (quiet) CHECK(!flash_on, "flash memory left awake");
		}
		if (!conn && t10 >= transmit_at) {
			int slots = event.h[0x6C / 2]; transmit_at += slots / 16; if (air[4] != 0x16) continue;
			air[11]++; last_cnt = air[11];                               /* what pads() does */
#if RARE_CONNECT
			set_type();
#endif
			CHECK((air_header & ~15) == 0x1D40, "header %04x", air_header); sent_packets++; open_packets += !(air_header & 15);
			uint32_t m = rtc() / 60; int fixed = m % 30 == 0, inside = rtc() % 60 > 4 && rtc() % 60 < 58 && t10 - closed_from > 200;      /* minutes 0 and 30; the first packet after a connection comes before the next heartbeat */
			if (off_for < 0) continue;                             /* after a jump to another night */
			if ((t10 - closed_from > 200 && t10 - closed_from < 8 * 6000) || (fixed && inside)) CHECK(slots == ADV_FAST, "slow at %02u:%02u", m / 60 % 24, m % 60);
			else if (t10 - closed_from > 11 * 6000 && !fixed && inside) CHECK(slots == ADV_SLOTS, "fast at %02u:%02u", m / 60 % 24, m % 60);
			if (!RARE_CONNECT || (t10 - closed_from > 200 && t10 - closed_from < 8 * 6000) || (fixed && inside)) CHECK(!(air_header & 15), "nobody can connect at %02u:%02u", m / 60 % 24, m % 60);
			else if (t10 - closed_from > 11 * 6000 && !fixed && inside && !faults) CHECK(air_header & 2, "open without reason at %02u:%02u", m / 60 % 24, m % 60);
		}
	}
	printf("%-34s wakes/min %5.2f, updates %5d, full %3d, minutes shown wrong %d, pump %4.0f ms per update (max %d), packets %d, battery %d, syncs %d\n%34s both ways %d, only white %d, only black %d, nothing %d: %.0f frames on average\n",
	       name, wakes / hours / 60, updates, fulls, wrong, (double)pump_time / (updates + fulls), longest_pump, packets, batt, syncs, "", kinds[3], kinds[2], kinds[1], kinds[0], (double)frames_sum / updates);
	printf("%34s %.0f transmissions per hour, %.0f of them connectable\n", "", sent_packets / hours, open_packets / hours);
	if (quiet && hours > 5 && !real_time) CHECK(fabs(sent_packets / hours / (58 * 60 * 1600. / ADV_SLOTS + 2 * 60 * 1600. / ADV_FAST) - 1) < .05, "%.0f transmissions per hour", sent_packets / hours);
	CHECK(wrong <= (connect_every ? 30 : 1), "%d minutes wrong", wrong);
	CHECK(quiet == 0 || stale_values <= 1, "%d times old values", stale_values);
	/* the phone sets a time up to half an hour off, that jumps over a full refresh or repeats one */
	CHECK(fulls >= hours * 2 - (connect_every ? 8 : 1) && (connect_every || fulls <= hours * 2 + (off_for < 0 ? 2 : 1)), "full refreshes %d", fulls);
	if (quiet) { CHECK(abs(updates + fulls - expected) <= 2 && (NIGHT_STEP_MIN || expected >= hours * 60 - 1), "updates %d, expected %d", updates + fulls, expected); CHECK(wakes / hours / 60 < max_wakes, "too many wake-ups");
		/* a comparison with the time chip right at a change of the second costs one measurement, about every 36 hours */
		CHECK(packets >= hours * 60 - 2 - hours / 36 && batt >= hours * 3, "packets"); CHECK(longest_pump < 3300, "pump on for %d ms", longest_pump); }
}

#if SUMMER_TIME
/* Every minute from 2026 to 2037 against the time zone data of this computer */
static void every_minute(void)
{
	int n[2] = { 0, 0 };
	for (time_t utc = 1767225600; utc < 2145916800; utc += 60) {
		struct tm a, b, c; time_t before = utc - 3600, earlier = utc - 7200; localtime_r(&utc, &a); localtime_r(&before, &b); localtime_r(&earlier, &c);
		long now = a.tm_gmtoff, then = b.tm_gmtoff;                    /* offset now and an hour ago; zone 60: the time chip runs on UTC */
		uint32_t clock_says = utc + then - 60;                         /* a clock that was not switched in the last hour, one minute earlier */
		for (int k = 0; k < 2; k++) {
			zone = k ? then / 60 : 0; clk.t.now = clock_says - zone * 60; s.autumn = then < c.tm_gmtoff; int32_t got = hour_shift();      /* switched back in the hour before that */
			CHECK(got == now - then, "shift by %d at %u, expected %ld", got, clock_says, now - then); n[now < then] += got != 0;
			if (now < then) { s.autumn = 1; CHECK(!hour_shift(), "a second time in October"); }
		}
		s.autumn = 1; clk.t.now = clock_says; zone = 0; hour_shift(); uint32_t m = clock_says / 60 % 1440; CHECK(!s.autumn || m < 239 || m == 1439, "still tonight at %u", clock_says);
	}
	s.autumn = 0; zone = 0; unpack_time(rtc(), &clk.t);
	printf("every minute from 2026 to 2037: %d in March, %d in October in which a shift is due (12 years x 60 minutes x 2)\n", n[0], n[1]); CHECK(n[0] == 1440 && n[1] == 1440, "%d %d", n[0], n[1]);
}
/* The nights in which summer time begins and ends, from 20:00 to 8:00 */
static void night(int year, int month, int connect_every, int hours_ahead)
{
	struct tm d = { .tm_year = year - 1900, .tm_mon = month - 1, .tm_mday = 31, .tm_hour = 1 }; time_t u = timegm(&d); char name[40];
	while (gmtime_r(&u, &d)->tm_wday) u -= 86400;
	int64_t by = ((u - 6 * 3600) * 100ll - (int64_t)t10) / 6000 * 6000; t10 += by; line_until += by; pump_on += by; flash_since += by; closed_from += by; transmit_at += by; for (int i = 1; i < 8; i++) tm[i].due += by;
	zone = hours_ahead * 60; on_connect(); phone_sets(1); s.autumn = 0; int before = shifts; real_time = 1; off_for = -9999; run(.1, "the time is set", 0, 0); off_for = 0; connect_at = 2600; faults = year % 2 == 0;      /* reading the chip fails now and then */
	sprintf(name, "%d-%02d-%02d%s%s", year, month, d.tm_mday, connect_every ? ", phone" : "", zone ? ", zone" : ""); run(12, name, connect_every, !connect_every && !faults); real_time = 0; connect_at = 1733; faults = 0;
	printf("%34s shifted %d time(s), for %d s not the real local time\n", "", shifts - before, off_for); CHECK(fabs(rtc_off - local_offset()) < 1.6, "%.1f s off in the end", rtc_off - local_offset());
	CHECK(shifts - before == 1 && (connect_every || last_error > t10 - 12 * 360000 || off_for < 32), "shifted %d times, %d s wrong", shifts - before, off_for); zone = 0;
}
#endif

int main(void)
{
	setenv("TZ", "Europe/Berlin", 1); tzset();
	uint8_t stock[25] = { 3, 2, 0x1A, 0x18, 0x14, 0x16, 0x95, 0xFE, 0x70, 0x20, 0x5B, 4, 7, 'A', 'D', 'D', 'R', 'E', 'S', 9, 4, 0x10, 2, 0, 0 };
	for (int i = 0; i < 25; i++) stock_adv[i] = air[3 + i] = stock[i];
	srand(SEED); t10 = 179816000000ull + 1234; rtc_off = 0; unpack_time(rtc(), &clk.t); clk.sync_armed = 1;
	for (int k = 0; k < 5; k++) waveform[15 * k + 2] = waveform[15 * k + 5] = 1;
	for (int last = 99, t = -2000; t <= 6000; t++) {               /* every temperature: both parts of the waveform have the right length */
		uint8_t old[17] = { 1 }, new[17] = { 2 }; temp_x100 = t; memcpy(shown, old, 17); send_waveform(new); sent = 0;
		int f, w = -drive(2, &f), b = drive(3, &f), third = settings[2 * 15 + 3] & 63;
		CHECK(white_enough(w) && w <= last && b == BLACK_FRAMES && third == (w + 1) / 3, "%.2f degrees: %d frames to white, %d to black", t / 100., w, b); last = w;
	}
	memset(shown, 0, 17); memset(chip, 0, 17); temp_x100 = 0;
	closed_from = t10; start_transmitting();
	clk.timer = timer_start(100, heartbeat); disp[D_BUSY] = 1; power(0); disp[D_BUSY] = 1;
	run(.2, "after power-up", 0, 0);
	run(48, "two days", 0, 1);
	frame_ms = 11.3; run(6, "cold: slower display", 0, 1);
	frame_ms = 9.3; run(6, "warm: faster display", 0, 1);
	frame_ms = 10.2; drift = 2e-4; run(24, "clock 0.02 % slow, RTC corrects", 0, 0); drift = -2e-4; run(24, "clock 0.02 % fast, RTC corrects", 0, 0); drift = 0; run(1, "settles", 0, 0);
	trial = 0x1FFF0; run(24, "installation on trial", 0, 1); CHECK(!confirmed && trial, "confirmed by itself");
	run(24, "a phone connects every 7 min", 420, 0); CHECK(confirmed == 1 && !trial && version_mark[1] == 'L', "confirmed %d times", confirmed);
	run(12, "afterwards", 0, 0); run(12, "and quiet again", 0, 1);
	if (RTC_PPM_X10) {                                             /* 20 days with a chip that is off by this much */
		drift = RTC_PPM_X10 * 1e-7; double before = rtc_off, off = fabs(drift) * 20 * 86400; moves = 0; run(20 * 24, "--ppm: 20 days, the chip is off", 0, 1);
		printf("%34s %.1f s off without correction, %.2f s with it, moved %d times\n", "", off, rtc_off - before, moves);
		CHECK(fabs(rtc_off - before) < 1.5, "%.2f s off", rtc_off - before); CHECK(abs(moves - (int)off) <= 1, "%d moves", moves); drift = 0;
	}
	if (RTC_PPM_X10) {                                             /* a wrong step or date would be caught in rtc_write() */
		drift = RTC_PPM_X10 * 1e-7; double before = rtc_off, off = fabs(drift) * 40 * 86400; moves = 0; faults = 1; run(40 * 24, "--ppm: 40 days, reading fails", 0, 0); faults = 0;
		printf("%34s %d wrong readings, moved %d times instead of %.0f, %.2f s off\n", "", read_errors, moves, off, rtc_off - before); CHECK(read_errors > 10 && abs(moves - (int)off) <= 3, "%d moves", moves); drift = 0;
	}
	CHECK(!shifts, "hours moved in winter");
#if SUMMER_TIME
	every_minute();
	for (int y = 2027; y < 2037; y++) for (int m = 3; m <= 10; m += 7) night(y, m, y % 3 == 0 ? 60 : 0, y % 4 == 0);
#endif
	printf("the display's chip forgot its picture %d times, was stuck %d times\n", forgot, was_stuck); CHECK(forgot > 100 && was_stuck > 100, "%d %d", forgot, was_stuck);
	broken_line = 1; run(72, "busy line fails: always ready", 0, 0);
	CHECK(s.refresh[0] >= TICKS(WHITE_FRAMES + BLACK_FRAMES) * 7 / 8 && s.refresh[1] >= TICKS(WHITE_FRAMES) * 7 / 8 && s.refresh[2] >= TICKS(BLACK_FRAMES) * 7 / 8, "waits too short: %d %d %d", s.refresh[0], s.refresh[1], s.refresh[2]);
	broken_line = 2; run(24, "busy line fails: always busy", 0, 0); CHECK(s.refresh[0] <= 150 + WHITE_FRAMES - WHITE_WARM && longest_pump <= 3600, "learned %d, pump %d ms", s.refresh[0], longest_pump);
	broken_line = 0; run(24, "works again", 0, 0); run(24, "and is quiet", 0, 1);
	puts(fails ? "FAILED" : "ALL PASS"); return !!fails;
}
