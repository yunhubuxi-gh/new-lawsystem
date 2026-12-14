// 图标按需注册。
//
// 之前在 main.js 里 `import * as ElementPlusIconsVue` 全量注册了两千多个图标，
// 实际用到的只有二十个——多出来的部分全进了主包。这里改成白名单：
// 新增页面用到新图标时，从这里补一行即可（漏了会渲染成空白，不会报错）。
import {
  ArrowDown,
  ArrowLeft,
  ChatDotRound,
  CircleCheck,
  DataAnalysis,
  DocumentChecked,
  Download,
  EditPen,
  Expand,
  FirstAidKit,
  Fold,
  List,
  Loading,
  Odometer,
  Plus,
  Reading,
  Search,
  Tools,
  UploadFilled,
  User
} from '@element-plus/icons-vue'

const icons = {
  ArrowDown,
  ArrowLeft,
  ChatDotRound,
  CircleCheck,
  DataAnalysis,
  DocumentChecked,
  Download,
  EditPen,
  Expand,
  FirstAidKit,
  Fold,
  List,
  Loading,
  Odometer,
  Plus,
  Reading,
  Search,
  Tools,
  UploadFilled,
  User
}

export function registerIcons(app) {
  for (const [name, component] of Object.entries(icons)) {
    app.component(name, component)
  }
}

export default icons
