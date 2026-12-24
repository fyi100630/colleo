//! A page of a PDF as a PNG, for the team's board (`colleo-windows pdf FILE N`),
//! drawn by Windows itself (Windows.Data.Pdf). It runs no script of the file.

use windows::Data::Pdf::{PdfDocument, PdfPageRenderOptions};
use windows::Storage::StorageFile;
use windows::Storage::Streams::{DataReader, InMemoryRandomAccessStream};
use windows::core::HSTRING;

/// The longer edge of the picture.
const EDGE: f64 = 1600.0;

fn document(path: &str) -> windows::core::Result<PdfDocument> {
    let file = StorageFile::GetFileFromPathAsync(&HSTRING::from(path))?.join()?;
    PdfDocument::LoadFromFileAsync(&file)?.join()
}

pub fn pages(path: &str) -> Result<u32, String> {
    document(path).and_then(|d| d.PageCount()).map_err(|e| e.message())
}

/// `n` counts from 0.
pub fn page(path: &str, n: u32) -> Result<Vec<u8>, String> {
    let draw = || -> windows::core::Result<Vec<u8>> {
        let page = document(path)?.GetPage(n)?;
        let size = page.Size()?;
        let k = EDGE / f64::from(size.Width.max(size.Height)).max(1.0);
        let options = PdfPageRenderOptions::new()?;
        options.SetDestinationWidth((f64::from(size.Width) * k).round().max(1.0) as u32)?;
        options.SetDestinationHeight((f64::from(size.Height) * k).round().max(1.0) as u32)?;
        let out = InMemoryRandomAccessStream::new()?;
        page.RenderWithOptionsToStreamAsync(&out, &options)?.join()?;
        let size = out.Size()? as u32;
        let reader = DataReader::CreateDataReader(&out.GetInputStreamAt(0)?)?;
        reader.LoadAsync(size)?.join()?;
        let mut bytes = vec![0u8; size as usize];
        reader.ReadBytes(&mut bytes)?;
        Ok(bytes)
    };
    draw().map_err(|e| e.message())
}
