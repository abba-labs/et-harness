//! Minimal synchronous binding to Ubuntu's libpq ABI. One owned connection per JSONL session.
use kernel_core::Error;
use std::ffi::{c_char, c_int, c_void, CStr, CString};
use std::ptr::{null, NonNull};
use std::time::Instant;

#[link(name = "libpq.so.5", kind = "dylib", modifiers = "+verbatim")]
extern "C" {
    fn PQconnectdb(info: *const c_char) -> *mut c_void;
    fn PQstatus(conn: *mut c_void) -> c_int;
    fn PQerrorMessage(conn: *mut c_void) -> *const c_char;
    fn PQfinish(conn: *mut c_void);
    fn PQexecParams(
        conn: *mut c_void,
        sql: *const c_char,
        count: c_int,
        types: *const u32,
        values: *const *const c_char,
        lengths: *const c_int,
        formats: *const c_int,
        binary: c_int,
    ) -> *mut c_void;
    fn PQresultStatus(result: *mut c_void) -> c_int;
    fn PQresultErrorMessage(result: *mut c_void) -> *const c_char;
    fn PQntuples(result: *mut c_void) -> c_int;
    fn PQgetvalue(result: *mut c_void, row: c_int, col: c_int) -> *const c_char;
    fn PQclear(result: *mut c_void);
}

pub(super) struct Connection {
    ptr: NonNull<c_void>,
    timed: bool,
    pub calls: u64,
    pub micros: u128,
}
struct QueryResult(NonNull<c_void>);
impl Drop for Connection {
    fn drop(&mut self) {
        unsafe { PQfinish(self.ptr.as_ptr()) }
    }
}
impl Drop for QueryResult {
    fn drop(&mut self) {
        unsafe { PQclear(self.0.as_ptr()) }
    }
}

fn database_error(message: String) -> Error {
    Error {
        code: "database_error",
        message,
    }
}
fn parameter(value: &str) -> Result<CString, Error> {
    CString::new(value).map_err(|_| Error {
        code: "invalid_input",
        message: "text contains NUL".into(),
    })
}
impl Connection {
    pub fn open() -> Result<Self, Error> {
        let info = c"client_encoding=UTF8";
        let ptr = NonNull::new(unsafe { PQconnectdb(info.as_ptr()) })
            .ok_or_else(|| database_error("could not allocate connection".into()))?;
        let conn = Self {
            ptr,
            timed: std::env::var("ET_KERNEL_TIMING").as_deref() == Ok("1"),
            calls: 0,
            micros: 0,
        };
        if unsafe { PQstatus(ptr.as_ptr()) } != 0 {
            return Err(database_error(
                unsafe { CStr::from_ptr(PQerrorMessage(ptr.as_ptr())) }
                    .to_string_lossy()
                    .trim()
                    .into(),
            ));
        }
        Ok(conn)
    }
    // SQL is static; all caller data uses libpq text parameters. Queries return one UTF-8 column.
    pub fn rows(&mut self, sql: &str, args: &[&str]) -> Result<Vec<String>, Error> {
        let sql = parameter(sql)?;
        let params: Vec<_> = args
            .iter()
            .map(|s| parameter(s))
            .collect::<Result<_, _>>()?;
        let pointers: Vec<_> = params.iter().map(|p| p.as_ptr()).collect();
        let start = self.timed.then(Instant::now);
        let raw = unsafe {
            PQexecParams(
                self.ptr.as_ptr(),
                sql.as_ptr(),
                pointers.len() as c_int,
                null(),
                pointers.as_ptr(),
                null(),
                null(),
                0,
            )
        };
        if let Some(start) = start {
            self.calls += 1;
            self.micros += start.elapsed().as_micros();
        }
        let result = QueryResult(
            NonNull::new(raw).ok_or_else(|| database_error("libpq returned no result".into()))?,
        );
        let p = result.0.as_ptr();
        // PGRES_COMMAND_OK and PGRES_TUPLES_OK.
        if !matches!(unsafe { PQresultStatus(p) }, 1 | 2) {
            return Err(database_error(
                unsafe { CStr::from_ptr(PQresultErrorMessage(p)) }
                    .to_string_lossy()
                    .trim()
                    .into(),
            ));
        }
        (0..unsafe { PQntuples(p) })
            .map(|row| {
                unsafe { CStr::from_ptr(PQgetvalue(p, row, 0)) }
                    .to_str()
                    .map(str::to_owned)
                    .map_err(|_| database_error("invalid UTF-8 in database result".into()))
            })
            .collect()
    }

    pub fn transaction<T>(
        &mut self,
        f: impl FnOnce(&mut Self) -> Result<T, Error>,
    ) -> Result<T, Error> {
        self.rows("BEGIN", &[])?;
        match f(self) {
            Ok(value) => {
                self.rows("COMMIT", &[])?;
                Ok(value)
            }
            Err(error) => {
                self.rows("ROLLBACK", &[])?;
                Err(error)
            }
        }
    }
}
