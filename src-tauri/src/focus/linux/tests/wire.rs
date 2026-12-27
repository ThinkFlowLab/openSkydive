use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::thread;
use std::time::Duration;

use x11rb::protocol::xproto::{self as x, Setup};
use x11rb::rust_connection::DefaultStream;
use x11rb::x11_utils::Serialize;

use super::*;

const ATOMS: Atoms = Atoms {
    _NET_ACTIVE_WINDOW: 101,
    _NET_CURRENT_DESKTOP: 102,
    _NET_WM_DESKTOP: 103,
    _NET_WM_PID: 104,
    _NET_WM_STATE: 105,
    _NET_WM_STATE_HIDDEN: 106,
};

fn pair() -> (Screen, UnixStream) {
    let (client, mut server) = UnixStream::pair().unwrap();
    server.set_read_timeout(Some(Duration::from_secs(2))).unwrap();
    let setup = Setup {
        status: 1,
        protocol_major_version: 11,
        length: 18,
        roots: vec![x::Screen::default()],
        resource_id_base: 0x200000,
        resource_id_mask: 0x1fffff,
        maximum_request_length: u16::MAX,
        ..Setup::default()
    };
    server.write_all(&setup.serialize()).unwrap();
    let stream = DefaultStream::from_unix_stream(client).unwrap().0;
    let connection = RustConnection::connect_to_stream(stream, 0).unwrap();
    server.read_exact(&mut [0; 12]).unwrap();
    (
        Screen {
            connection,
            root: 99,
            atoms: ATOMS,
        },
        server,
    )
}

fn serve(mut server: UnixStream, active: u32, owner: u32) -> Vec<u8> {
    let mut sent = vec![];
    for seq in 1u16..30 {
        let mut req = [0; 64];
        if server.read_exact(&mut req[..4]).is_err() {
            break;
        }
        let size = usize::from(u16::from_ne_bytes([req[2], req[3]])) * 4;
        server.read_exact(&mut req[4..size]).unwrap();
        let mut reply = [0; 36];
        reply[0] = 1;
        reply[2..4].copy_from_slice(&seq.to_ne_bytes());
        match req[0] {
            x::GET_PROPERTY_REQUEST => {
                let window = u32::from_ne_bytes(req[4..8].try_into().unwrap());
                assert_eq!(req[1], 0);
                assert_eq!(&req[16..20], &[0; 4]);
                let value = match req[8] {
                    101 => active,
                    104 if window == 42 => 17,
                    104 => owner,
                    _ => 0,
                };
                reply[1] = 32;
                reply[4] = 1;
                reply[8] = 6;
                reply[16] = 1;
                reply[32..].copy_from_slice(&value.to_ne_bytes());
                server.write_all(&reply).unwrap();
            }
            x::SEND_EVENT_REQUEST => {
                assert_eq!(req[1], 0);
                assert_eq!(req[4], 99);
                assert_eq!(req[16], 42);
                assert_eq!(req[20], 101);
                sent.extend_from_slice(&req[24..44]);
            }
            x::GET_INPUT_FOCUS_REQUEST => server.write_all(&reply[..32]).unwrap(),
            code => panic!("unexpected X11 request {code}"),
        }
    }
    sent
}

#[test]
fn the_window_manager_receives_only_a_valid_request_from_the_bar() {
    let saved = (42, 17);
    *LAST.lock().unwrap() = Some(saved);
    for (window, pid, success, send) in [
        (42, 17, true, false),
        (1, std::process::id(), true, true),
        (2, 31, false, false),
        (0, 17, false, false),
        (1, 0, false, false),
        (2, 1, false, false),
    ] {
        let (screen, remote) = pair();
        let server = thread::spawn(move || serve(remote, window, pid));
        match screen.active().unwrap() {
            Focus::Between => assert_eq!(window, 0),
            Focus::Window(owner) => {
                assert_ne!(window, 0);
                assert_eq!(owner, (pid != 0).then_some((window, pid)));
            }
        }
        assert_eq!(screen.activate(saved).unwrap(), success);
        assert!(!screen.activate((42, 18)).unwrap());
        drop(screen);
        let sent = server.join().unwrap();
        if send {
            let mut expected = [0; 20];
            expected[0] = 2;
            assert_eq!(sent, expected);
        } else {
            assert!(sent.is_empty());
        }
    }
}

#[test]
fn the_watcher_waits_for_the_active_window_property() {
    let (screen, _server) = pair();
    let changed = |atom| {
        Event::PropertyNotify(x::PropertyNotifyEvent {
            atom,
            ..Default::default()
        })
    };
    assert!(screen.focus_changed(changed(101)));
    assert!(!screen.focus_changed(changed(103)));
}
