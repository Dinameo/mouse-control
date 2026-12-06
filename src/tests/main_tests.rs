use agent_desktop_core::{AdapterError, AppError, DeliveryDisposition, RetryDisposition};
use clap::Parser;

#[test]
fn visual_debug_flags_accept_snapshot_and_click() {
    for args in [
        vec![
            "agent-desktop",
            "snapshot",
            "--app",
            "TextEdit",
            "--skeleton",
            "-i",
            "--debug",
            "--screenshot",
            "/tmp/skeleton.html",
        ],
        vec![
            "agent-desktop",
            "click",
            "@sdemo:e1",
            "--debug",
            "--screenshot",
            "/tmp/click.html",
        ],
    ] {
        assert!(crate::Cli::try_parse_from(args).is_ok());
    }
}

#[test]
fn visual_debug_flags_require_explicit_capture_consent_and_path() {
    for flags in [vec!["--debug"], vec!["--screenshot", "/tmp/debug.html"]] {
        let mut args = vec!["agent-desktop", "snapshot"];
        args.extend(flags);
        assert!(crate::Cli::try_parse_from(args).is_err());
    }
}

#[path = "batch_seen_set_tests.rs"]
mod batch_seen_set_tests;

#[cfg(target_os = "macos")]
#[path = "sandbox_provider_suites.rs"]
mod sandbox_provider_suites;

#[test]
fn pre_dispatch_failures_are_always_safe_to_retry() {
    for error in [
        AppError::from(AdapterError::internal("trace setup failed")),
        AppError::from(std::io::Error::other("read failed")),
    ] {
        let AppError::Adapter(error) = crate::pre_dispatch_error(error) else {
            panic!("pre-dispatch error must be normalized to AdapterError");
        };
        assert_eq!(error.disposition.retry(), RetryDisposition::Safe);
        assert_eq!(
            error.disposition.delivery(),
            DeliveryDisposition::NotDelivered
        );
    }
}

#[test]
fn mc_shorthand_rewrites_cu_actions_and_preserves_standard_commands() {
    fn run(argv: &[&str]) -> Vec<String> {
        crate::rewrite_mc_shorthand_args(argv.iter().map(std::ffi::OsString::from).collect())
            .into_iter()
            .map(|s| s.to_string_lossy().into_owned())
            .collect()
    }

    assert_eq!(
        run(&["mc", "windows", "--title", "Notepad"]),
        vec!["mc", "mc", "windows", "--title", "Notepad"]
    );
    assert_eq!(
        run(&[r"C:\Users\nhan\.cargo\bin\MC.EXE", "act", "--window", "Notepad"]),
        vec![r"C:\Users\nhan\.cargo\bin\MC.EXE", "mc", "act", "--window", "Notepad"]
    );
    assert_eq!(
        run(&["mc.exe", "hub", "--no-overlay"]),
        vec!["mc.exe", "mc", "hub", "--no-overlay"]
    );
    assert_eq!(
        run(&["mc", "ocr", "--bounds", "0,0,100,100"]),
        vec!["mc", "mc", "ocr", "--bounds", "0,0,100,100"]
    );
    assert_eq!(
        run(&["mc", "snapshot", "--window", "Notepad"]),
        vec!["mc", "mc", "snapshot", "--window", "Notepad"]
    );
    assert_eq!(
        run(&["mc", "snapshot", "--window=Notepad", "--diff"]),
        vec!["mc", "mc", "snapshot", "--window=Notepad", "--diff"]
    );

    // Must NOT rewrite standard top-level flags/commands or non-mc binaries:
    for unchanged in [
        &["mc", "--version"][..],
        &["mc", "--help"][..],
        &["mc", "list-windows"][..],
        &["mc", "snapshot", "--app", "Notepad"][..],
        &["mc", "mc", "windows"][..],
        &["mc", "cu", "windows"][..],
        &["mouse-control", "windows"][..],
        &["agent-desktop", "windows"][..],
    ] {
        let expected: Vec<String> = unchanged.iter().map(|s| (*s).to_owned()).collect();
        assert_eq!(run(unchanged), expected, "unexpected rewrite for {unchanged:?}");
    }
}
