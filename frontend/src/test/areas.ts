/**
 * The app loads an area when somebody opens it. Tests load them all before they start, so that
 * a slow computer does not spend the time of the first test on it.
 */
import '@/routes/admin'
import '@/routes/admin/knowledge'
import '@/routes/admin/setup'
import '@/routes/conversations'
import '@/routes/customer'
import '@/routes/technician'
