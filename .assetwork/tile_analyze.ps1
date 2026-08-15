Add-Type -AssemblyName System.Drawing
function Analyze($path, $name) {
  $b = [System.Drawing.Bitmap]::FromFile($path)
  $tw = [math]::Floor($b.Width / 32); $th = [math]::Floor($b.Height / 32)
  Write-Host ("=== {0} ({1}x{2} tiles)" -f $name, $tw, $th)
  for ($r = 0; $r -lt $th; $r++) {
    $line = ""
    for ($c = 0; $c -lt $tw; $c++) {
      $rs=0; $gs=0; $bs=0; $as=0; $n=0
      for ($py = 4; $py -lt 32; $py += 4) {
        for ($px = 4; $px -lt 32; $px += 4) {
          $p = $b.GetPixel($c*32+$px, $r*32+$py)
          $rs += $p.R; $gs += $p.G; $bs += $p.B; $as += $p.A; $n++
        }
      }
      $ar=[math]::Round($rs/$n); $ag=[math]::Round($gs/$n); $ab=[math]::Round($bs/$n); $aa=[math]::Round($as/$n)
      # 主色调分类字符：G=绿 W=水蓝 D=土棕 S=沙 P=植物杂 O=其他
      $ch = 'O'
      if ($aa -lt 200) { $ch = 'T' }
      elseif ($ab -gt $ag -and $ab -gt 100) { $ch = 'W' }
      elseif ($ag -gt $ar + 15 -and $ag -gt $ab + 10) { $ch = 'G' }
      elseif ($ar -gt $ag + 20 -and $ar -gt 100) { $ch = 'D' }
      elseif ($ar -gt 150 -and $ag -gt 140 -and $ab -gt 90) { $ch = 'S' }
      $line += ("{0}({1},{2},{3}) " -f $ch, $ar, $ag, $ab)
    }
    Write-Host $line
  }
  $b.Dispose()
}
$base = 'D:\python_work_home\my-ai-town\frontend\public\assets\lpc\'
Analyze ($base + 'grass.png') 'grass'
Analyze ($base + 'water.png') 'water'
Analyze ($base + 'dirt.png') 'dirt'
Analyze ($base + 'sand.png') 'sand'
Analyze ($base + 'fence.png') 'fence'
