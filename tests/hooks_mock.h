/* Stand-ins for the stock firmware's functions and variables (test_hooks.c) */
extern volatile struct clock clk;
extern volatile uint32_t pending;
extern volatile int16_t zone;
extern volatile uint8_t disp[48], air[34], stock_adv[25];
extern volatile uint16_t air_header;
extern volatile uint8_t *volatile adv_event;
extern volatile int16_t temp_x100;
extern volatile uint8_t humidity, battery;
extern int busy_line(void);
#define CLOCK        (&clk)
#define PENDING_TIME pending
#define ZONE         zone
#define DISP         disp
#define TEMP_X100    temp_x100
#define HUMIDITY     humidity
#define BATTERY      battery
#define STOCK_ADV    stock_adv
#define AIR          air
#define AIR_HEADER   air_header
#define ADV_EVENT    adv_event
#define DISPLAY_BUSY busy_line()
#define CONTENT      ((void *)0)
#define KIND         1              /* LN; for the others there is test_days.py */
#define SHOWN        shown
#define WAVEFORM     waveform
extern uint8_t shown[17], waveform[75];
void send_settings(void);
#define divide(a, b) ((a) / (b))
void unpack_time(uint32_t, volatile struct tm8 *);
void rtc_sync(void);
void rtc_write(uint32_t);
int sensor_busy(void);
void every_tick(volatile struct tm8 *);
void new_values(const uint8_t *);
int display_task(void);
void build_content(void);
void send_content(void *);
void display_reset(void);
void display_power(void);
uint8_t timer_start(uint32_t, void (*)(void));
void stock_restart(void);
void timer_cancel(uint8_t);
int task_state(int);
int set_adv_data(const uint8_t *, int, const uint8_t *, int);
void flash_wake(void);
void flash_sleep(int);
void flash_bus_off(void);
void flash_init(void);
int flash_write(const void *, uint32_t, uint32_t);
extern volatile uint8_t version_mark[6];
#define VERSION_MARK version_mark
