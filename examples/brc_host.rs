//! Experimental bridge for an already running trusted host. Keep loaded
//! until process exit. Do not fork, unload or change the working directory.
use std::{
    ffi::{CStr, CString, c_char},
    sync::Mutex,
};
static HOST: Mutex<Option<brc::Compiler>> = Mutex::new(None);

/// Returns null on invalid pointer (null), panic, failed initialization or
/// a poisoned host. Release successful responses with brc_free.
///
/// # Safety
/// Pass a live NUL-terminated string for the duration of this call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn brc_call(p: *const c_char) -> *mut c_char {
    if p.is_null() {
        return std::ptr::null_mut();
    }
    std::panic::catch_unwind(|| {
        // SAFETY: the caller keeps the C string alive until we return.
        let line = unsafe { CStr::from_ptr(p) }.to_str().ok()?;
        let mut host = HOST.lock().ok()?;
        if host.is_none() {
            *host = Some(brc::Compiler::new().ok()?);
        }
        let response = host.as_mut()?.request(line);
        Some(CString::new(response.to_string()).ok()?.into_raw())
    })
    .ok()
    .flatten()
    .unwrap_or(std::ptr::null_mut())
}

/// # Safety
/// Pass null or one unmodified live result from brc_call, exactly once.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn brc_free(p: *mut c_char) {
    if !p.is_null() {
        // SAFETY: the caller transfers our allocation back to its owner.
        drop(unsafe { CString::from_raw(p) });
    }
}
