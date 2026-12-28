use super::*;

const FIXTURES: &str = include_str!("../../../protocol/fixtures.jsonl");
const MAIN: Screen = Screen { x: 0.0, y: 0.0, w: 1440.0, h: 900.0, units: 1.0 };

fn mark(n: u32, x: f64, y: f64) -> Mark {
    Mark { n, x, y, w: 40.0, h: 20.0 }
}

fn numbers(marks: &[Mark]) -> Numbers {
    Numbers { id: "n1".into(), marks: marks.to_vec(), outlined: false, seconds: 30 }
}

#[test]
fn the_line_in_the_fixtures_is_read_and_no_other_is() {
    let read: Vec<Numbers> = FIXTURES.lines().filter_map(read).collect();
    assert_eq!(read.len(), 1);
    assert_eq!((read[0].id.as_str(), read[0].seconds, read[0].outlined), ("n1", 30, false));
    assert_eq!(read[0].marks[1], Mark { n: 2, x: -240.5, y: 40.0, w: 18.0, h: 18.0 });
}

#[test]
fn a_broken_line_is_no_line_about_numbers() {
    for line in ["Traceback", r#"{"dir":"command","type":"numbers","id":"n1","marks":[],"outlined":false,"seconds":1}"#,
                 r#"{"dir":"event","type":"numbers","id":"n1","marks":[{"n":1}],"outlined":false,"seconds":1}"#] {
        assert_eq!(super::read(line), None, "{line}");
    }
}

#[test]
fn what_the_bridge_is_told_is_in_the_fixtures() {
    let told: Value = serde_json::from_str(&shown_command("n1", &[1])).unwrap();
    assert!(FIXTURES.lines().any(|line| serde_json::from_str::<Value>(line).unwrap() == told));
    assert_eq!(shown_command("n2", &[]), r#"{"dir":"command","id":"n2","shown":[],"type":"numbers_shown"}"#);
}

#[test]
fn a_control_on_the_main_screen_keeps_its_place() {
    let (at, drawing) = numbers(&[mark(3, 100.0, 50.0)]).placed(&[MAIN]).unwrap();
    assert_eq!((at, drawing.marks), (0, vec![mark(3, 100.0, 50.0)]));
}

#[test]
fn a_mac_screen_is_counted_in_points() {
    let retina = Screen::new(((2880, 200), (3840, 2160)), 2.0, true);
    assert_eq!(retina, Screen { x: 1440.0, y: 100.0, w: 1920.0, h: 1080.0, units: 1.0 });
    let (at, drawing) = numbers(&[mark(1, 1450.0, 120.0)]).placed(&[MAIN, retina]).unwrap();
    assert_eq!((at, drawing.marks), (1, vec![mark(1, 10.0, 20.0)]));
}

#[test]
fn a_scaled_screen_elsewhere_is_counted_in_its_pixels() {
    let left = Screen::new(((-1920, 0), (1920, 1080)), 1.5, false);
    assert_eq!(left, Screen { x: -1920.0, y: 0.0, w: 1920.0, h: 1080.0, units: 1.5 });
    let (at, drawing) = numbers(&[mark(1, -1770.0, 30.0)]).placed(&[MAIN, left]).unwrap();
    assert_eq!(at, 1);
    assert_eq!(drawing.marks[0], Mark { n: 1, x: 100.0, y: 20.0, w: 40.0 / 1.5, h: 20.0 / 1.5 });
}

#[test]
fn a_window_over_two_screens_has_numbers_where_most_of_it_is() {
    let right = Screen { x: 1440.0, ..MAIN };
    let marks = [mark(1, 1400.0, 10.0), mark(2, 1500.0, 10.0), mark(3, 1600.0, 10.0)];
    let (at, drawing) = numbers(&marks).placed(&[MAIN, right]).unwrap();
    assert_eq!((at, drawing.marks.iter().map(|mark| mark.n).collect::<Vec<_>>()), (1, vec![2, 3]));
    let (at, _) = numbers(&[mark(1, 0.0, 0.0), mark(2, 1500.0, 0.0)]).placed(&[MAIN, right]).unwrap();
    assert_eq!(at, 0, "the first of two that have as many");
}

#[test]
fn a_control_belongs_to_the_screen_its_middle_is_on() {
    assert!(numbers(&[mark(1, 1419.0, 0.0)]).placed(&[MAIN]).is_some());
    assert!(numbers(&[mark(1, 1420.0, 0.0)]).placed(&[MAIN]).is_none());
    assert!(numbers(&[mark(1, 0.0, 889.0)]).placed(&[MAIN]).is_some());
    assert!(numbers(&[mark(1, 0.0, 890.0)]).placed(&[MAIN]).is_none());
    assert!(numbers(&[mark(1, -21.0, 0.0)]).placed(&[MAIN]).is_none());
    assert!(numbers(&[mark(1, 0.0, -11.0)]).placed(&[MAIN]).is_none());
}

/// Where tao puts a window that comes from a screen of `from` scale, in points on a Mac and in pixels elsewhere.
fn lands((at, size): (Position, Size), from: f64, points: bool) -> (f64, f64, f64, f64) {
    if points {
        let (at, size) = (at.to_logical::<f64>(from), size.to_logical::<f64>(from));
        return (at.x, at.y, size.width, size.height);
    }
    let (at, size) = (at.to_physical::<f64>(from), size.to_physical::<f64>(from));
    (at.x, at.y, size.width, size.height)
}

#[test]
fn a_window_covers_a_screen_of_another_scale_on_a_mac() {
    // A Retina screen of 1440 points and an ordinary one to its right, which tao gives at 1440 of its own pixels.
    let ordinary = Screen::new(((1440, 0), (1920, 1080)), 1.0, true);
    let retina = Screen::new(((0, 0), (2880, 1800)), 2.0, true);
    for from in [1.0, 2.0] {
        assert_eq!(lands(cover(ordinary, true), from, true), (1440.0, 0.0, 1920.0, 1080.0), "from {from}x");
        assert_eq!(lands(cover(retina, true), from, true), (0.0, 0.0, 1440.0, 900.0), "from {from}x");
    }
}

#[test]
fn a_window_covers_a_screen_of_another_scale_on_windows() {
    let left = Screen::new(((-1920, 40), (1920, 1080)), 1.0, false);
    let main = Screen::new(((0, 0), (3840, 2160)), 2.0, false);
    for from in [1.0, 1.5, 2.0] {
        assert_eq!(lands(cover(left, false), from, false), (-1920.0, 40.0, 1920.0, 1080.0), "from {from}x");
        assert_eq!(lands(cover(main, false), from, false), (0.0, 0.0, 3840.0, 2160.0), "from {from}x");
    }
}

#[test]
fn the_line_that_takes_numbers_away_is_read_as_that() {
    assert_eq!(super::read(&gone_line("n7")), Some(Numbers::gone("n7")));
}

#[test]
fn numbers_are_up_until_they_go_or_others_come() {
    let mut board = Board::default();
    assert!(!board.is_up() && board.screen().is_none());
    let drawing = board.put(&numbers(&[mark(4, 10.0, 10.0), mark(5, 9000.0, 10.0)]), &[MAIN]).unwrap();
    assert_eq!(drawing.marks, [mark(4, 10.0, 10.0)]);
    assert_eq!((board.is_up(), board.screen(), board.shown("n1")), (true, Some(MAIN), Some([4].as_slice())));
    assert_eq!(board.shown("n0"), None);
    assert_eq!(board.put(&Numbers::gone("n1"), &[MAIN]), None);
    assert!(!board.is_up() && board.shown("n1").is_none());
    assert_eq!(Numbers::gone("n1"), Numbers { id: "n1".into(), marks: vec![], outlined: false, seconds: 0 });
}

#[test]
fn esc_takes_them_away_unless_it_stops_something() {
    let mut board = Board::default();
    assert_eq!(board.let_go(false), None);
    board.put(&numbers(&[mark(4, 10.0, 10.0)]), &[MAIN]);
    assert_eq!((board.let_go(false), board.let_go(true)), (Some("n1"), None));
}

#[test]
fn nothing_is_drawn_without_a_control_or_a_screen() {
    assert_eq!(numbers(&[]).placed(&[MAIN]), None);
    assert_eq!(numbers(&[mark(1, 0.0, 0.0)]).placed(&[]), None);
}
